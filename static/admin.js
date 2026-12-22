"use strict";
const stopRun=document.getElementById("end-run"), info=document.getElementById("device-info");
const note=document.getElementById("device-note");
let current=null;
async function updateDevice(){
  try {
    const r=await workoutFetch("/admin/status");
    if(!r.ok) throw Error();
    current=await r.json();
    const status={running:"训练中",stopping:"正在结束",starting:"正在启动",stopped:"空闲",testing:"设备测试中",error:"上次运行异常"};
    info.textContent=status[current.state] || "等待设备";
    const active=["starting","running","stopping","testing"].includes(current.state);
    if(active) info.textContent+="　·　"+current.username;
    if(current.state==="running") info.textContent+="　·　推理 "+Number(current.fps || 0).toFixed(1)+" FPS";
    stopRun.hidden=!(current.run_id && ["running","starting"].includes(current.state));
  } catch {
    info.textContent="无法获取状态，将自动重试";
    stopRun.hidden=true;
  }
}
stopRun.onclick=async()=>{
  const run=current;
  if(!run || !confirm("结束 "+run.username+" 的训练 #"+run.run_id+" 并保存？")) return;
  stopRun.disabled=true;
  try {
    const r=await workoutFetch("/admin/stop",{method:"POST",body:new URLSearchParams({run_id:run.run_id})});
    note.textContent=r.ok?"已通知设备结束训练。":"状态已变化，请重新核对。";
  } catch {note.textContent="连接中断，请核对设备状态。"}
  finally {stopRun.disabled=false;updateDevice();}
};
updateDevice();
setInterval(updateDevice,2000);
