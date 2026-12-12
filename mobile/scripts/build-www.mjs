// Copies the FillScout web app into www/ for the phone apps and points it at the live server.
// API_BASE overrides the server, e.g. API_BASE=https://fillscout.co.uk/fuel npm run build
import { readFileSync, writeFileSync, mkdirSync, copyFileSync } from "node:fs";
const SRC = new URL("../../snagd/fuel/static/", import.meta.url);
const OUT = new URL("../www/", import.meta.url);
const BASE = (process.env.API_BASE || "https://fillscout.co.uk/fuel").replace(/\/$/, "");
mkdirSync(OUT, { recursive: true });
let html = readFileSync(new URL("index.html", SRC), "utf8");
html = html.replace(/<link rel="manifest"[^>]*>\n?/, "")
           .replace("<script>", `<script>window.PR_BASE=${JSON.stringify(BASE)};</script>\n<script>`);
if (!html.includes("window.PR_BASE")) throw new Error("could not inject PR_BASE");
writeFileSync(new URL("index.html", OUT), html);
for (const f of ["icon-180.png", "icon-192.png", "icon-512.png"]) copyFileSync(new URL(f, SRC), new URL(f, OUT));
console.log(`www/ built, API at ${BASE}`);
