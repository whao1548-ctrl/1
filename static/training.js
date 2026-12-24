"use strict";
const el = id => document.getElementById(id);
const [labels, initial] = JSON.parse(el("initial").textContent);
const phases = {IDLE:"准备",START:"动作中",PEAK:"关键位置",RETURN:"还原",COMPLETED:"完成",PAUSED:"暂停判断"};
const names = {starting:"启动中",running:"训练中",busy:"设备使用中",stopping:"正在结束并保存",stopped:"等待开始",error:"训练中断"};
const tracking = {no_pose:"请让全身进入画面", multiple_people:"画面中有多人，请单人入镜", reconnecting:"摄像头重连中",waiting:"等待摄像头"};
const fmt = n => Number.isFinite(n) ? n.toFixed(1) : "—";
let stream = "", nextProgress = 0, pending = false, tick, lastRun, phaseUntil = 0, sequence = 0;
function progress(p) {
  el("day").value = el("today").textContent = p.day;
  for (const k in labels) {
    const done = p.done[k] || 0, target = p.targets[k];
    el("progress-"+k).textContent = target ? done+" / "+target+" 次" : done+" 次 · 未设目标";
    el("bar-"+k).max = target || 1;
    el("bar-"+k).value = target ? done : 0;
  }
}
progress(initial);
async function preview(id) {
  const key = id ? id+"&mirror="+Number(el("mirror").checked) : "";
  if (key === stream) return;
  stream = key;
  el("video").hidden = !key;
  el("placeholder").hidden = !!key;
  el("video").removeAttribute("src");
  if (!key) return;
  try {
    const r = await workoutFetch("/api/training/preview", {method:"POST",body:new URLSearchParams({run:id})});
    if (!r.ok) throw Error();
    const {ticket} = await r.json();
    if (key===stream) el("video").src = "/training/video?run="+key+"&ticket="+encodeURIComponent(ticket);
  } catch {
    if (key===stream) preview(null);
  }
}
el("video").onerror = () => preview(null);
el("mirror").checked = localStorage.getItem("mirror") === "1";
el("mirror").onchange = () => {
  localStorage.setItem("mirror", Number(el("mirror").checked));
  if (stream) preview(lastRun);
};
const picker = el("exercise-picker");
const guides = {
  squat: "侧身站直，保持双脚稳定，再开始下蹲",
  lunge: "侧身前后分腿站稳，保持分腿完成下蹲和还原",
  pushup: "侧身撑起，保持肩、髋和脚踝入镜",
  curl: "侧身站稳，先伸展手臂，让手腕和肘部入镜"
};
function selection() {
  return picker.querySelector("input:checked")?.value;
}
function updatePicker() {
  const choice = selection();
  el("start").disabled = pending || picker.disabled || !choice;
  el("setup-guide").textContent = guides[choice] || "先选一个动作，再开始训练";
}
picker.onchange = updatePicker;
let wasActive=false, lastEvent;
async function updateSummary() {
  try {
    const res = await workoutFetch("/training");
    if (!res.ok || res.redirected) return;
    const doc = new DOMParser().parseFromString(await res.text(),"text/html");
    for (const id of ["week","total","common"]) el(id).replaceWith(doc.getElementById(id));
    progress(JSON.parse(doc.getElementById("initial").textContent)[1]);
  } catch {
    nextProgress=0;
  }
}
function render(s) {
  const live = s.state === "running", active = live || s.state === "starting";
  const inSession = active || s.state === "stopping";
  const ended = ["stopped","error"].includes(s.state);
  if (wasActive && ended) {
    for (const option of picker.querySelectorAll("input")) option.checked = false;
  }
  picker.hidden = inSession;
  picker.disabled = pending || !ended;
  el("session-exercise").hidden = !inSession;
  updatePicker();
  el("stop").disabled = pending || !active;
  el("live-state").textContent = (!active && s.state==="stopped" && s.run_id) ? "已保存 · 本次结束" : names[s.state];
  el("exercise").textContent = labels[s.exercise] || "";
  el("rep-count").textContent = s.reps?.[s.exercise] || 0;
  if (inSession) {
    el("setup-guide").textContent = guides[s.exercise];
    const hint = s.reason === "姿势匹配" ? "" : s.reason;
    el("tracking-guide").textContent = tracking[s.tracking] || hint || guides[s.exercise];
  }
  if (lastRun !== s.run_id) phaseUntil = 0;
  if (s.phase==="COMPLETED" || (wasActive && s.event && s.event !== lastEvent && s.last_valid)) phaseUntil = Date.now()+700;
  lastEvent=s.event;
  el("phase").textContent = live ? (Date.now()<phaseUntil ? "完成" : phases[s.phase]) : "待机";
  const angleNames = {knee:"膝", elbow:"肘", hip:"髋", neck_angle:"头颈"};
  const angles = Object.entries(s.angles || {}).map(([key,value])=>angleNames[key]+" "+value+"°").join("　");
  el("pose-overlay").hidden = !live || !angles && !s.live_cue;
  el("pose-angles").textContent = angles;
  el("pose-cue").textContent = s.live_cue || "";
  const scoreLabel = s.score_exercise ? labels[s.score_exercise]+(s.last_valid ? " · 有效" : " · 未计数") : "动作反馈";
  el("score-label").textContent = ended && s.score_exercise ? "上次训练 · "+scoreLabel : scoreLabel;
  el("score").textContent = s.score == null ? "" : fmt(s.score)+" 分";
  const advice = s.feedback?.join("。") || (s.score_exercise ? "已完成，保持节奏。" : guides[s.exercise]);
  const currentAdvice = s.live_cue || advice || "";
  if (el("feedback").textContent !== currentAdvice) el("feedback").textContent = currentAdvice;
  el("score-feedback").hidden = inSession;
  el("score-feedback").textContent = advice || "完成一次动作后，这里会显示评分与建议。";
  el("error").textContent = s.error || "";
  el("rates").textContent = live ? "采集 "+fmt(s.capture_fps)+" · 推理 "+fmt(s.fps)+" · 有效 "+fmt(s.valid_fps)+" FPS" : "等待摄像头启动";
  el("timing").textContent = live ? s.mode+" ｜ 读取 "+fmt(s.read_ms)+" ms · 推理 "+fmt(s.processing_ms)+" ms · 已跳过 "+s.dropped+" 帧" : "训练结束后，可在记录详情查看本次表现。";
  if (s.progress) progress(s.progress);
  el("last-result").hidden = !(ended && s.run_id);
  if (ended && s.run_id) {
    el("last-result").href = "/training/history/"+s.run_id;
    el("last-result").textContent = "上次训练 · "+labels[s.exercise]+" "+(s.reps?.[s.exercise] || 0)+" 次 · 查看详情 →";
  }
  if (wasActive && ended) updateSummary();
  wasActive = active || s.state==="stopping";
  lastRun = s.run_id;
  preview(live ? s.run_id : null);
}
async function refresh() {
  clearTimeout(tick);
  const mine = ++sequence;
  let delay = 1500;
  try {
    const getProgress = Date.now() >= nextProgress;
    const res = await workoutFetch("/api/training/status?progress="+Number(getProgress), {signal:AbortSignal.timeout(5500)});
    if (res.status===401) return location.replace("/login");
    if (!res.ok) throw Error();
    const s = await res.json();
    if (mine !== sequence) return;
    if (s.progress) nextProgress = Date.now()+1800;
    render(s);
    if (["starting","running","stopping"].includes(s.state)) delay=120;
  } catch {
    if (mine !== sequence) return;
    preview(null);
    el("pose-overlay").hidden = true;
    el("live-state").textContent="连接中断，正在重试";
    picker.disabled = true;
    el("start").disabled=el("stop").disabled=true;
  } finally {
    if (mine===sequence) tick=setTimeout(refresh, delay);
  }
}
async function control(action) {
  const exercise = selection();
  if (pending || (action === "start" && (picker.disabled || !exercise))) return;
  pending=true;
  picker.disabled = true;
  clearTimeout(tick);
  sequence++;
  el("start").disabled=el("stop").disabled=true;
  try {
    const body = action === "start" ? new URLSearchParams({exercise}) : undefined;
    const res = await workoutFetch("/api/training/"+action, {
      method: "POST", body, signal: AbortSignal.timeout(10000)
    });
    if (res.status===401 || res.status===403) return location.reload();
    const reply = await res.json();
    if (!res.ok || !(reply.started || reply.stopping)) throw Error();
  } catch {
    el("error").textContent="状态已变化或设备正忙，请稍后重试";
    await new Promise(resolve=>setTimeout(resolve,1600));
  } finally {
    pending=false;
    nextProgress=0;
    refresh();
  }
}
el("start").onclick=()=>control("start");
el("stop").onclick=()=>control("stop");
refresh();
