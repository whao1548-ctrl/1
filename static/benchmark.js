const runTest = document.getElementById("run-test");
const cancelTest = document.getElementById("cancel-test");
const message = document.getElementById("test-message");
const table = document.getElementById("test-rows");
const options = {method:"POST", headers:{"X-CSRF-Token":document.querySelector('meta[name="csrf"]').content}};
let poll;
async function compare(start=false) {
  clearTimeout(poll);
  runTest.disabled = true;
  try {
    const response = await workoutFetch("/api/benchmark",start ? options : {});
    if (response.status===401) return location.replace("/admin/login");
    const data = await response.json();
    const busy = ["testing","stopping"].includes(data.state);
    cancelTest.hidden = !busy;
    runTest.disabled = busy;
    message.textContent = data.error || (busy ? "正在测试推理宽度 "+data.width+"，请保持相同的动作节奏。" :
      data.cancelled ? "已停止测试" : data.results ? "对比完成。结果仅供参考，原设置保持不变。" : "");
    table.replaceChildren();
    for (const r of data.results || []) {
      const tr = table.insertRow();
      for (const field of ["width","capture","fps","valid","tracking","read","median","p95","mode"])
        tr.insertCell().textContent = r[field];
    }
    if (busy) poll=setTimeout(()=>compare(),1000);
  } catch {
    message.textContent="无法读取对比结果，请刷新页面";
    runTest.disabled=false;
  }
}
runTest.onclick=()=>compare(true);
cancelTest.onclick=async()=>{
  await workoutFetch("/api/benchmark/stop",options);
  compare();
};
compare();
