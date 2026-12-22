"use strict";
const management = document.body.classList.contains("admin");
const tabKey = management ? "coachAdmin" : "coachUser";
const loginPath = management ? "/admin/login" : "/login";
if (document.body.classList.contains("entry")) sessionStorage.removeItem(tabKey);
function workoutFetch(path, options={}) {
  const headers = new Headers(options.headers);
  headers.set("X-Tab-Token",sessionStorage.getItem(tabKey) || "");
  if (options.method === "POST") headers.set("X-CSRF-Token",document.querySelector('meta[name="csrf"]').content);
  return fetch(path,{...options,headers}).then(res=>{
    if (res.status===401) location.replace(loginPath);
    return res;
  });
}
addEventListener("pageshow", e=>{
  if (e.persisted) location.reload();
});

document.addEventListener("submit", e=>{
  if (e.target.dataset.confirm && !confirm(e.target.dataset.confirm)) e.preventDefault();
});
