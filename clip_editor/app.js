const samples = [{id:"sample",order:1,duration:37.47,start:0,end:1124,file:"sample.mp4",copy:"Two speakers discuss better signs for the library.",reason:"Practice on the original EZProp sample.",excerpt:"Two-speaker EZProp practice recording.",decision:"Needs review"}];
const destinations = [
  { id: "shorts", name: "YouTube Shorts", mark: "▶", className: "youtube" },
  { id: "reels", name: "Instagram Reels", mark: "◎", className: "instagram" },
  { id: "tiktok", name: "TikTok", mark: "♪", className: "tiktok" },
];
const STORE_KEY = "youtube-clipper-site-v1";
const $ = (selector) => document.querySelector(selector);
const clipGrid = $("#clip-grid");
let userClips = [];
let uploadedObjectUrl = null;
let toastTimer;
let state = readState();

function readState() {
  try {
    const saved = JSON.parse(localStorage.getItem(STORE_KEY));
    return {
      decisions: { "13": "Approved", "27": "Skipped", ...(saved?.decisions || {}) },
      copies: { ...(saved?.copies || {}) },
      destinations: Array.isArray(saved?.destinations) ? saved.destinations : ["shorts", "reels", "tiktok"],
    };
  } catch {
    return { decisions: { "13": "Approved", "27": "Skipped" }, copies: {}, destinations: ["shorts", "reels", "tiktok"] };
  }
}

function persist() {
  localStorage.setItem(STORE_KEY, JSON.stringify(state));
}

function escapeHTML(value) {
  return String(value).replace(/[&<>"']/g, (character) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[character]);
}

function timestamp(seconds) {
  const whole = Math.floor(seconds);
  const hours = Math.floor(whole / 3600);
  const minutes = Math.floor((whole % 3600) / 60);
  const secs = whole % 60;
  return hours ? `${hours}:${String(minutes).padStart(2, "0")}:${String(secs).padStart(2, "0")}` : `${String(minutes).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

function allClips() {
  const demoClips = uploadedObjectUrl ? [] : samples.map((clip) => ({ ...clip, local: false, src: `./assets/${clip.file}`, copy: state.copies[clip.id] ?? clip.copy, decision: state.decisions[clip.id] ?? clip.decision }));
  return [...demoClips, ...userClips];
}

function showToast(message) {
  const toast = $("#toast");
  toast.textContent = message;
  toast.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast.classList.remove("show"), 2600);
}

function statusClass(decision) {
  return decision === "Approved" ? "approved" : decision === "Skipped" ? "skipped" : "";
}

function renderClips() {
  const clips = allClips();
  $("#clip-count-chip").textContent = String(clips.length);
  $("#nav-review-count").textContent = String(clips.length);
  if (!clips.length) {
    clipGrid.innerHTML = '<div class="empty-review"><strong>Your review is clear.</strong><span>Add a video to make a clip preview.</span></div>';
    return;
  }
  clipGrid.innerHTML = clips.map((clip, index) => {
    const label = clip.local ? "NEW CLIP" : `MOMENT ${String(index + 1).padStart(2, "0")}`;
    const status = clip.decision || "Needs review";
    return `<article class="clip-card" data-clip-id="${escapeHTML(clip.id)}">
      <div class="clip-media"><video src="${escapeHTML(clip.src)}" controls playsinline preload="metadata" aria-label="${escapeHTML(`Clip ${index + 1} preview`)}"></video><span class="clip-position">${label}</span><span class="clip-duration">${escapeHTML(Number(clip.duration).toFixed(1))}s</span>${clip.local ? '<span class="clip-quality">BROWSER EXPORT</span>' : '<span class="clip-quality">9:16 · CAPTIONED</span>'}</div>
      <div class="clip-body"><div class="clip-topline"><h3>${clip.local ? "Your new clip" : `Clip ${index + 1}`}</h3><span class="decision-badge ${statusClass(status)}">${escapeHTML(status)}</span></div>
        <p class="clip-reason">${escapeHTML(clip.reason)}</p>${clip.excerpt ? `<p class="clip-excerpt">“${escapeHTML(clip.excerpt)}”</p>` : ""}
        <label class="copy-label" for="copy-${escapeHTML(clip.id)}">POST COPY</label><textarea class="clip-copy" id="copy-${escapeHTML(clip.id)}" maxlength="500" data-copy-id="${escapeHTML(clip.id)}">${escapeHTML(clip.copy)}</textarea>
        <div class="clip-actions"><button class="clip-action approve" data-decision="Approved" data-id="${escapeHTML(clip.id)}">✓ Approve</button><button class="clip-action" data-decision="Skipped" data-id="${escapeHTML(clip.id)}">Skip</button></div>
        <a class="download-clip" href="${escapeHTML(clip.src)}" download="${escapeHTML(clip.local ? `clip-${clip.id}.webm` : `kennedy-clip-${clip.order}.mp4`)}">Download clip <span aria-hidden="true">↓</span></a>
      </div></article>`;
  }).join("");
}

function renderStats() {
  const clips = allClips();
  const approved = clips.filter((clip) => clip.decision === "Approved").length;
  const skipped = clips.filter((clip) => clip.decision === "Skipped").length;
  $("#stat-clips").textContent = String(clips.length).padStart(2, "0");
  $("#stat-approved").textContent = String(approved).padStart(2, "0");
  $("#stat-skipped").textContent = String(skipped).padStart(2, "0");
}

function renderQueue() {
  const approved = allClips().filter((clip) => clip.decision === "Approved");
  const chosen = destinations.filter((destination) => state.destinations.includes(destination.id));
  const rows = approved.flatMap((clip, index) => chosen.map((destination) => ({ clip, destination, index })));
  const tableWrap = $(".queue-table-wrap");
  const empty = $("#queue-empty");
  tableWrap.classList.toggle("hidden", rows.length === 0);
  empty.classList.toggle("hidden", rows.length !== 0);
  if (!rows.length) {
    $("#queue-body").innerHTML = "";
    return;
  }
  $("#queue-body").innerHTML = rows.map(({ clip, destination, index }) => `<tr>
    ${index % chosen.length === 0 ? `<td rowspan="${chosen.length}" class="queue-clip-cell"><img class="queue-thumb" src="${escapeHTML(clip.src)}" alt="" /><span><strong>${escapeHTML(clip.local ? "Your new clip" : "Clip " + clip.order)}</strong><small>${escapeHTML(Number(clip.duration).toFixed(1))} sec · 9:16</small></span></td>` : ""}
    <td class="queue-destination"><span class="destination-logo ${destination.className}">${destination.mark}</span> ${destination.name}</td><td class="queue-copy" title="${escapeHTML(clip.copy)}">${escapeHTML(clip.copy)}</td><td><span class="queue-status">Dry run · queued</span></td></tr>`).join("");
}

function render() {
  renderClips();
  renderStats();
  renderQueue();
}

function showUploader() {
  $("#demo-source-content").classList.add("hidden");
  $("#upload-content").classList.remove("hidden");
  $("#source-title").textContent = uploadedObjectUrl ? "Your uploaded video" : "Add a video to get started";
  $("#upload-content").scrollIntoView({ behavior: "smooth", block: "center" });
  setTimeout(() => $("#video-file").focus(), 400);
}

function resetUploader() {
  if (uploadedObjectUrl) URL.revokeObjectURL(uploadedObjectUrl);
  uploadedObjectUrl = null;
  userClips.forEach((clip) => URL.revokeObjectURL(clip.src));
  userClips = [];
  $("#video-file").value = "";
  $("#manual-editor").classList.add("hidden");
  $("#source-player").removeAttribute("src");
  $("#demo-source-content").classList.remove("hidden");
  $("#upload-content").classList.add("hidden");
  $("#source-title").textContent = "Rice University, 1962";
  $("#breadcrumb-project").textContent = "Rice University, 1962";
  $("#source-duration").textContent = "17:47";
  $("#source-stat-label").textContent = "Rice address · 1962";
  $("#sample-project").classList.add("selected");
  render();
}

function importVideo(file) {
  if (!file || !file.type.startsWith("video/")) return;
  if (file.size > 2_000_000_000) {
    showToast("Choose a video smaller than 2 GB.");
    return;
  }
  if (uploadedObjectUrl) URL.revokeObjectURL(uploadedObjectUrl);
  uploadedObjectUrl = URL.createObjectURL(file);
  const player = $("#source-player");
  player.src = uploadedObjectUrl;
  player.onloadedmetadata = () => {
    const length = Number.isFinite(player.duration) ? player.duration : 30;
    $("#uploaded-name").textContent = file.name;
    $("#uploaded-meta").textContent = `${timestamp(length)} source · ${Math.round(file.size / 1_000_000)} MB · local to this browser`;
    $("#source-duration").textContent = timestamp(length);
    $("#source-stat-label").textContent = "Local video · this browser";
    $("#clip-start").max = String(Math.max(0, length - 10));
    $("#clip-end").max = String(length);
    $("#clip-end").value = String(Math.min(20, Math.floor(length)));
    $("#manual-editor").classList.remove("hidden");
    $("#source-title").textContent = file.name;
    $("#breadcrumb-project").textContent = "New video";
    $("#sample-project").classList.remove("selected");
    player.focus();
    showToast("Video ready. Choose a 10–30 second excerpt.");
  };
  player.onerror = () => showToast("This video could not be opened in your browser.");
}

function wrapCaption(context, text, maxWidth) {
  const words = text.trim().split(/\s+/).filter(Boolean);
  const lines = [];
  let line = "";
  for (const word of words) {
    const candidate = line ? `${line} ${word}` : word;
    if (context.measureText(candidate).width > maxWidth && line) {
      lines.push(line);
      line = word;
    } else line = candidate;
  }
  if (line) lines.push(line);
  return lines.slice(0, 3);
}

function drawVerticalFrame(context, canvas, video, caption) {
  const width = canvas.width;
  const height = canvas.height;
  if (video.videoWidth && video.videoHeight) {
    const scale = Math.max(width / video.videoWidth, height / video.videoHeight);
    const drawWidth = video.videoWidth * scale;
    const drawHeight = video.videoHeight * scale;
    context.fillStyle = "#101714";
    context.fillRect(0, 0, width, height);
    context.drawImage(video, (width - drawWidth) / 2, (height - drawHeight) / 2, drawWidth, drawHeight);
  }
  if (!caption) return;
  const upper = caption.toLocaleUpperCase();
  let fontSize = 45;
  context.font = `800 ${fontSize}px Manrope, Arial, sans-serif`;
  let lines = wrapCaption(context, upper, width - 90);
  while (lines.some((line) => context.measureText(line).width > width - 90) && fontSize > 30) {
    fontSize -= 2;
    context.font = `800 ${fontSize}px Manrope, Arial, sans-serif`;
    lines = wrapCaption(context, upper, width - 90);
  }
  const lineHeight = fontSize * 1.2;
  const boxHeight = lines.length * lineHeight + 48;
  const boxY = height - boxHeight - 100;
  context.fillStyle = "#101714d9";
  context.beginPath();
  context.roundRect(35, boxY, width - 70, boxHeight, 18);
  context.fill();
  context.textAlign = "center";
  context.textBaseline = "middle";
  context.font = `800 ${fontSize}px Manrope, Arial, sans-serif`;
  context.fillStyle = "#f7fff9";
  lines.forEach((line, index) => context.fillText(line, width / 2, boxY + 24 + lineHeight * (index + .5), width - 92));
  context.fillStyle = "#75edb5";
  context.fillRect(width / 2 - 48, boxY + boxHeight - 10, 96, 4);
}

async function exportClip() {
  const video = $("#source-player");
  const start = Number($("#clip-start").value);
  const end = Number($("#clip-end").value);
  const caption = $("#clip-caption").value.trim();
  if (!video.src || !Number.isFinite(video.duration)) return showToast("Choose a video first.");
  if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start || end - start < 10 || end - start > 30) return showToast("Choose a clip between 10 and 30 seconds.");
  if (end > video.duration) return showToast("The clip end is beyond the video length.");
  if (!caption) return showToast("Add a short caption for your clip.");
  if (!window.MediaRecorder || !HTMLCanvasElement.prototype.captureStream || !video.captureStream) return showToast("Clip export needs a recent version of Chrome or Edge.");
  const button = $("#create-clip");
  button.disabled = true;
  button.textContent = "Rendering your clip…";
  const canvas = document.createElement("canvas");
  canvas.width = 720;
  canvas.height = 1280;
  const context = canvas.getContext("2d");
  const canvasStream = canvas.captureStream(30);
  let sourceStream;
  let recorder;
  try {
    sourceStream = video.captureStream();
    const outputStream = new MediaStream([...canvasStream.getVideoTracks(), ...sourceStream.getAudioTracks()]);
    const preferred = "video/webm;codecs=vp9,opus";
    recorder = new MediaRecorder(outputStream, { mimeType: MediaRecorder.isTypeSupported(preferred) ? preferred : "video/webm" });
    const chunks = [];
    recorder.ondataavailable = (event) => { if (event.data.size) chunks.push(event.data); };
    const finished = new Promise((resolve, reject) => {
      recorder.onstop = () => resolve(new Blob(chunks, { type: recorder.mimeType || "video/webm" }));
      recorder.onerror = (event) => reject(event.error || new Error("The browser stopped recording the clip."));
    });
    await new Promise((resolve, reject) => {
      const ready = () => { video.removeEventListener("seeked", ready); resolve(); };
      video.addEventListener("seeked", ready, { once: true });
      video.currentTime = start;
      if (Math.abs(video.currentTime - start) < .05) { video.removeEventListener("seeked", ready); resolve(); }
      setTimeout(() => { video.removeEventListener("seeked", ready); reject(new Error("Could not seek to the selected start time.")); }, 5000);
    });
    await video.play();
    recorder.start(250);
    let raf;
    const renderFrame = () => {
      drawVerticalFrame(context, canvas, video, caption);
      if (video.currentTime >= end || video.ended) {
        video.pause();
        if (recorder.state !== "inactive") recorder.stop();
        return;
      }
      raf = requestAnimationFrame(renderFrame);
    };
    renderFrame();
    const blob = await Promise.race([finished, new Promise((_, reject) => setTimeout(() => reject(new Error("Clip export timed out.")), (end - start) * 2500))]);
    cancelAnimationFrame(raf);
    outputStream.getTracks().forEach((track) => track.stop());
    const outputUrl = URL.createObjectURL(blob);
    const id = `local-${Date.now()}`;
    userClips.unshift({ id, order: 0, local: true, src: outputUrl, duration: end - start, start, end, file: `clip-${id}.webm`, copy: caption, reason: `Created from ${$("#uploaded-name").textContent} in this browser.`, excerpt: "", decision: "Needs review" });
    render();
    $("#review").scrollIntoView({ behavior: "smooth", block: "start" });
    showToast("Your vertical clip is ready for review.");
  } catch (error) {
    if (recorder && recorder.state !== "inactive") recorder.stop();
    showToast(error?.message?.includes("play") ? "Allow video playback to finish the export." : "The browser could not export this clip. Try a shorter excerpt.");
  } finally {
    video.pause();
    if (sourceStream) sourceStream.getTracks().forEach((track) => track.stop());
    canvasStream.getTracks().forEach((track) => track.stop());
    button.disabled = false;
    button.textContent = "Create vertical clip";
  }
}

clipGrid.addEventListener("input", (event) => {
  const target = event.target;
  if (!target.matches("[data-copy-id]")) return;
  const id = target.dataset.copyId;
  const local = userClips.find((clip) => clip.id === id);
  if (local) local.copy = target.value;
  else state.copies[id] = target.value;
  persist();
  renderQueue();
});

clipGrid.addEventListener("click", (event) => {
  const button = event.target.closest("[data-decision]");
  if (!button) return;
  const { id, decision } = button.dataset;
  const local = userClips.find((clip) => clip.id === id);
  if (local) local.decision = decision;
  else state.decisions[id] = decision;
  persist();
  render();
  showToast(decision === "Approved" ? "Clip approved and added to the dry-run queue." : "Clip skipped.");
});

$("#add-video").addEventListener("click", showUploader);
$("#choose-video").addEventListener("click", showUploader);
$("#new-project").addEventListener("click", showUploader);
$("#sample-project").addEventListener("click", resetUploader);
$("#video-file").addEventListener("change", (event) => importVideo(event.target.files?.[0]));
const dropZone = document.querySelector(".drop-zone");
dropZone.addEventListener("dragover", (event) => { event.preventDefault(); dropZone.classList.add("dragging"); });
dropZone.addEventListener("dragleave", () => dropZone.classList.remove("dragging"));
dropZone.addEventListener("drop", (event) => { event.preventDefault(); dropZone.classList.remove("dragging"); importVideo(event.dataTransfer.files?.[0]); });
$("#create-clip").addEventListener("click", exportClip);
$("#help-button").addEventListener("click", () => $("#about-dialog").showModal());
$("#reset-demo").addEventListener("click", () => {
  localStorage.removeItem(STORE_KEY);
  state = { decisions: { "13": "Approved", "27": "Skipped" }, copies: {}, destinations: ["shorts", "reels", "tiktok"] };
  resetUploader();
  showToast("Sample project reset.");
});

document.querySelectorAll(".destination-option input").forEach((input) => {
  input.checked = state.destinations.includes(input.value);
  input.addEventListener("change", () => {
    state.destinations = [...document.querySelectorAll(".destination-option input:checked")].map((item) => item.value);
    persist();
    renderQueue();
  });
});

$("#download-queue").addEventListener("click", () => {
  const approved = allClips().filter((clip) => clip.decision === "Approved");
  const chosen = destinations.filter((destination) => state.destinations.includes(destination.id));
  if (!approved.length || !chosen.length) return showToast("Approve a clip and select a destination first.");
  const rows = [["Clip", "Duration (sec)", "Destination", "Post copy", "Status"], ...approved.flatMap((clip) => chosen.map((destination) => [clip.local ? "Your new clip" : `Clip ${clip.order}`, Number(clip.duration).toFixed(1), destination.name, clip.copy, "Dry run · queued"]))];
  const csv = rows.map((row) => row.map((cell) => `"${String(cell).replace(/"/g, '""')}"`).join(",")).join("\r\n");
  const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = "ezprop-queue.csv";
  link.click();
  URL.revokeObjectURL(url);
  showToast("Queue CSV downloaded.");
});

$("#sort-button").addEventListener("click", () => showToast("Showing the model's strongest moments first."));
$("#help-button").addEventListener("keydown", (event) => { if (event.key === "Escape") $("#about-dialog").close(); });
render();
