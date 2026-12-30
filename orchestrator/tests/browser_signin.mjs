// Drive headless Chromium over the DevTools protocol: open /login, type, submit, report what the page shows.
import { spawn } from "node:child_process";
const [bin, base, profile] = process.argv.slice(2);
const chrome = spawn(bin, ["--headless", "--remote-debugging-port=0", "--ignore-certificate-errors",
  "--no-sandbox", `--user-data-dir=${profile}`, "about:blank"]);
const port = await new Promise((ok) => chrome.stderr.on("data", (d) => { const m = /ws:\/\/127.0.0.1:(\d+)/.exec(d); if (m) ok(m[1]); }));
const [page] = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).filter((t) => t.type === "page");
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((ok) => (ws.onopen = ok));
let id = 0; const waiting = new Map();
ws.onmessage = (e) => { const m = JSON.parse(e.data); waiting.get(m.id)?.(m.result); };
const send = (method, params = {}) => new Promise((ok) => { waiting.set(++id, ok); ws.send(JSON.stringify({ id, method, params })); });
const run = async (expression) => (await send("Runtime.evaluate", { expression, returnByValue: true })).result.value;
const pause = () => new Promise((ok) => setTimeout(ok, 1500));
const show = async (label) => console.log(label, JSON.stringify(await run("[location.pathname, document.body.innerText.slice(0, 90)]")));
await send("Page.navigate", { url: `${base}/login` }); await pause();
await run(`document.querySelector('[name=name]').value='admin';document.querySelector('[name=password]').value='correct horse battery staple';document.querySelector('form').submit()`);
await pause(); await show("after sign-in:");
if (await run("!!document.querySelector('form[action=\"/pause\"]')")) {
  await run("document.querySelector('form[action=\"/pause\"]').submit()"); await pause(); await show("after Pause:");
}
chrome.kill(); process.exit(0);
