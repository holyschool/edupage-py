#!/usr/bin/env python3
"""Simple read-only curriculum browser for EduPage.

Logs in from the command line, then serves the subject plans, topics and
materials on a local web page and opens it in your browser. Uses only the
standard library, so there is nothing extra to install.
"""

import argparse
import getpass
import json
import os
import sys
import tempfile
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from edupage_api import Edupage
from edupage_api.compression import RequestData
from edupage_api.exceptions import (
    BadCredentialsException,
    CaptchaException,
    RequestError,
    RetryLaterException,
    SecondFactorFailedException,
)
from edupage_api.plans import CoursePlan, CurriculumPlan, PlanTopic


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Browse EduPage subject plans in your browser."
    )
    parser.add_argument("-u", "--username", help="EduPage username or e-mail")
    parser.add_argument(
        "-s", "--subdomain", help="School subdomain (SUBDOMAIN.edupage.org)"
    )
    parser.add_argument(
        "--host", default="127.0.0.1", help="Address to listen on (default: 127.0.0.1)"
    )
    parser.add_argument(
        "--port", type=int, default=8765, help="Port to listen on (default: 8765)"
    )
    parser.add_argument(
        "--no-browser", action="store_true", help="Do not open the browser"
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Dump the raw PlanBrowser responses to a temporary directory",
    )
    return parser.parse_args()


def send_with_retry(send) -> None:
    while True:
        try:
            send()
            return
        except RetryLaterException as error:
            print(f"Sending in {error.retry_in_seconds} seconds...")
            time.sleep(error.retry_in_seconds)


def complete_two_factor(edupage: Edupage, second_factor) -> None:
    if second_factor.device_names:
        print("Devices: " + ", ".join(second_factor.device_names))

    while not edupage.is_logged_in:
        code = input(
            "2FA code (blank = confirm in the mobile app, 'email' = send a code): "
        ).strip()

        try:
            if not code:
                print("Waiting for confirmation in the EduPage app...")
                while not second_factor.is_confirmed():
                    time.sleep(0.5)
                second_factor.finish()
            elif code.lower() == "email":
                send_with_retry(second_factor.send_email_code)
                print(f"Code sent to {second_factor.email or 'your e-mail'}.")
            elif code.lower() == "resend":
                send_with_retry(second_factor.resend_notifications)
            else:
                second_factor.finish_with_code(code)
        except SecondFactorFailedException:
            print("Wrong code, or it expired. Try again.")
        except RequestError as error:
            print(f"EduPage error: {error}")


def login(args: argparse.Namespace) -> Edupage | None:
    username = args.username or input("Username: ").strip()
    subdomain = args.subdomain or input("School subdomain: ").strip()
    password = os.environ.get("EDUPAGE_PASSWORD") or getpass.getpass("Password: ")

    edupage = Edupage()

    try:
        second_factor = edupage.login(username, password, subdomain)
    except BadCredentialsException:
        print("Wrong username or password.", file=sys.stderr)
        return None
    except CaptchaException:
        print(
            "EduPage is asking for a captcha. Log in once in the browser.",
            file=sys.stderr,
        )
        return None

    if second_factor is not None:
        try:
            complete_two_factor(edupage, second_factor)
        except SecondFactorFailedException:
            print("Second factor failed.", file=sys.stderr)
            return None

    if not edupage.is_logged_in:
        print("Login failed.", file=sys.stderr)
        return None

    return edupage


def course_json(plan: CoursePlan) -> dict:
    return {
        "plan_id": plan.plan_id,
        "subject": plan.subject,
        "class_name": plan.class_name,
        "teachers": plan.teachers,
    }


def material_json(material) -> dict:
    material_type = material.material_type
    if hasattr(material_type, "value"):
        material_type = material_type.value

    return {
        "object_id": material.object_id,
        "topic_id": material.topic_id,
        "kind": material.kind,
        "material_type": material_type,
        "name": material.name,
    }


def topic_json(topic: PlanTopic) -> dict:
    return {
        "topic_id": topic.topic_id,
        "name": topic.name,
        "chapter_id": topic.chapter_id,
        "done": topic.done,
        "planned_lessons": topic.planned_lessons,
        "taught_lessons": topic.taught_lessons,
        "last_taught": topic.last_taught,
        "materials": [material_json(m) for m in topic.materials],
    }


def plan_json(plan: CurriculumPlan) -> dict:
    return {
        "plan_id": plan.plan_id,
        "topics": [topic_json(t) for t in plan.topics],
        "chapters": [
            {
                "chapter_id": chapter.chapter_id,
                "name": chapter.name,
                "num_cards": chapter.num_cards,
            }
            for chapter in plan.chapters
        ],
        "stats": {
            "total": len(plan.topics),
            "taught": sum(1 for topic in plan.topics if topic.done),
        },
    }


def build_handler(edupage: Edupage, plans: list[CoursePlan]):
    lock = threading.Lock()
    plan_cache: dict[str, CurriculumPlan | None] = {}
    material_cache: dict[str, dict | None] = {}
    files_cache: dict[str, list | None] = {}

    class Handler(BaseHTTPRequestHandler):
        server_version = "EduPagePlans/0.1"

        def log_message(self, format, *args):
            pass

        def do_GET(self):
            parsed = urlparse(self.path)
            query = parse_qs(parsed.query)

            try:
                if parsed.path == "/":
                    self.send_body(INDEX_HTML.encode(), "text/html; charset=utf-8")
                elif parsed.path == "/api/plans":
                    self.send_json([course_json(plan) for plan in plans])
                elif parsed.path == "/api/plan":
                    self.handle_plan(query)
                elif parsed.path == "/api/material":
                    self.handle_material(query)
                elif parsed.path == "/api/material-files":
                    self.handle_material_files(query)
                elif parsed.path == "/api/file":
                    self.handle_file(query)
                else:
                    self.send_error_body(404, "Not found")
            except RequestError as error:
                self.send_error_body(502, f"EduPage error: {error}")
            except (BrokenPipeError, ConnectionResetError):
                pass

        def handle_plan(self, query: dict):
            plan_id = (query.get("id") or [""])[0]
            if not plan_id:
                self.send_error_body(400, "Missing id")
                return

            detail = plan_cache.get(plan_id)
            if detail is None and plan_id not in plan_cache:
                with lock:
                    detail = edupage.get_plan(plan_id, include_materials=True)
                plan_cache[plan_id] = detail

            if detail is None:
                self.send_error_body(404, "Plan not found")
                return

            self.send_json(plan_json(detail))

        def handle_material(self, query: dict):
            test_id = (query.get("id") or [""])[0]
            if not test_id:
                self.send_error_body(400, "Missing id")
                return

            material = material_cache.get(test_id)
            if material is None and test_id not in material_cache:
                with lock:
                    material = edupage.get_material(test_id)
                material_cache[test_id] = material

            if material is None:
                self.send_error_body(404, "Material not found")
                return

            self.send_json(material)

        def material_files(self, test_id: str):
            files = files_cache.get(test_id)
            if files is None and test_id not in files_cache:
                with lock:
                    files = edupage.get_material_files(test_id)
                files_cache[test_id] = files

            return files

        def handle_material_files(self, query: dict):
            test_id = (query.get("id") or [""])[0]
            if not test_id:
                self.send_error_body(400, "Missing id")
                return

            files = self.material_files(test_id)
            if files is None:
                self.send_error_body(404, "Material not found")
                return

            self.send_json(
                [{"index": index, "name": item.name} for index, item in enumerate(files)]
            )

        def handle_file(self, query: dict):
            test_id = (query.get("id") or [""])[0]
            index_value = (query.get("index") or [""])[0]

            if not test_id:
                self.send_error_body(400, "Missing id")
                return

            try:
                index = int(index_value)
            except ValueError:
                self.send_error_body(400, "Invalid index")
                return

            files = self.material_files(test_id)
            if files is None:
                self.send_error_body(404, "Material not found")
                return

            if not 0 <= index < len(files):
                self.send_error_body(404, "File not found")
                return

            selected = files[index]

            with lock:
                body = edupage.download_material_file(selected.src)

            self.send_file(body, selected.name)

        def send_file(self, body: bytes, filename: str):
            ascii_name = (
                filename.encode("ascii", "ignore").decode().replace('"', "").strip()
            ) or "material"

            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(body)))
            self.send_header(
                "Content-Disposition",
                f"attachment; filename=\"{ascii_name}\"; "
                f"filename*=UTF-8''{quote(filename)}",
            )
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, payload):
            body = json.dumps(payload, ensure_ascii=False).encode()
            self.send_body(body, "application/json; charset=utf-8")

        def send_body(self, body: bytes, content_type: str):
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def send_error_body(self, status: int, message: str):
            body = message.encode()
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return Handler


INDEX_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>EduPage Curriculum</title>
<style>
  :root {
    --bg: #0f1115;
    --panel: #171a21;
    --panel-2: #1e222b;
    --line: #2a2f3a;
    --text: #e6e9ef;
    --muted: #8b93a7;
    --accent: #6ea8fe;
    --ok: #3ddc97;
    --todo: #3a4050;
  }
  * { box-sizing: border-box; }
  html, body { height: 100%; }
  body {
    margin: 0;
    background: var(--bg);
    color: var(--text);
    font: 14px/1.5 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  }
  #app { display: grid; grid-template-columns: 280px 1fr; height: 100%; }
  aside {
    background: var(--panel);
    border-right: 1px solid var(--line);
    display: flex;
    flex-direction: column;
    min-height: 0;
  }
  .brand { padding: 18px 18px 10px; font-weight: 600; letter-spacing: .2px; }
  .brand span { color: var(--muted); font-weight: 400; }
  #search {
    margin: 0 14px 12px;
    padding: 8px 10px;
    background: var(--panel-2);
    border: 1px solid var(--line);
    border-radius: 8px;
    color: var(--text);
    outline: none;
  }
  #search:focus { border-color: var(--accent); }
  #plans { overflow-y: auto; flex: 1; padding: 0 8px 12px; }
  #plans button {
    display: block;
    width: 100%;
    text-align: left;
    padding: 9px 10px;
    margin-bottom: 2px;
    border: 0;
    border-radius: 8px;
    background: transparent;
    color: var(--text);
    cursor: pointer;
    font: inherit;
  }
  #plans button:hover { background: var(--panel-2); }
  #plans button.active { background: #24324a; }
  #plans .subject { display: block; font-weight: 500; }
  #plans .sub { display: block; color: var(--muted); font-size: 12px; }
  #status {
    padding: 10px 18px;
    border-top: 1px solid var(--line);
    color: var(--muted);
    font-size: 12px;
  }
  main { overflow-y: auto; padding: 26px 34px 60px; }
  #plan-header {
    display: flex;
    justify-content: space-between;
    align-items: flex-end;
    gap: 24px;
    padding-bottom: 18px;
    border-bottom: 1px solid var(--line);
    margin-bottom: 18px;
  }
  #plan-header h1 { margin: 0; font-size: 24px; }
  .muted { color: var(--muted); }
  #plan-header p { margin: 4px 0 0; }
  .progress { min-width: 190px; text-align: right; }
  .bar {
    height: 8px;
    background: var(--todo);
    border-radius: 999px;
    overflow: hidden;
    margin-bottom: 6px;
  }
  .bar span { display: block; height: 100%; background: var(--ok); }
  h2.chapter {
    font-size: 12px;
    text-transform: uppercase;
    letter-spacing: .08em;
    color: var(--muted);
    margin: 22px 0 8px;
  }
  .topic { border: 1px solid var(--line); border-radius: 10px; margin-bottom: 8px; overflow: hidden; }
  .topic-head {
    display: flex;
    align-items: center;
    gap: 10px;
    width: 100%;
    padding: 11px 14px;
    background: var(--panel);
    color: var(--text);
    border: 0;
    cursor: pointer;
    text-align: left;
    font: inherit;
  }
  .topic-head:hover { background: var(--panel-2); }
  .dot { width: 9px; height: 9px; border-radius: 50%; flex: none; }
  .topic.done .dot { background: var(--ok); }
  .topic.todo .dot { background: var(--todo); }
  .topic .name { flex: 1; }
  .topic .meta { color: var(--muted); font-size: 12px; white-space: nowrap; }
  .materials { padding: 4px 14px 12px 33px; background: var(--panel); }
  .materials.hidden { display: none; }
  .material {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 10px;
    padding: 6px 0;
  }
  .material .mname { flex: 1; }
  .file-list {
    flex-basis: 100%;
    display: flex;
    flex-wrap: wrap;
    gap: 6px 14px;
    padding: 2px 0 4px 2px;
  }
  .file-list a { color: var(--accent); font-size: 12px; }
  .material button:disabled { opacity: .55; cursor: default; }
  .badge {
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: .04em;
    color: var(--accent);
    border: 1px solid #33507d;
    background: #1b2740;
    border-radius: 999px;
    padding: 1px 8px;
    flex: none;
  }
  .material button {
    background: transparent;
    color: var(--accent);
    border: 1px solid #33507d;
    border-radius: 7px;
    padding: 3px 10px;
    cursor: pointer;
    font: inherit;
    font-size: 12px;
  }
  .material button:hover { background: #1b2740; }
  #modal {
    position: fixed;
    inset: 0;
    background: rgba(0, 0, 0, .65);
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 40px;
  }
  #modal.hidden { display: none; }
  .sheet {
    background: var(--panel);
    border: 1px solid var(--line);
    border-radius: 12px;
    width: min(900px, 100%);
    max-height: 100%;
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }
  .sheet-head {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 12px 16px;
    border-bottom: 1px solid var(--line);
    font-weight: 600;
  }
  .sheet-head button {
    background: transparent;
    border: 0;
    color: var(--muted);
    font-size: 22px;
    line-height: 1;
    cursor: pointer;
  }
  #modal-body {
    margin: 0;
    padding: 16px;
    overflow: auto;
    font: 12px/1.5 ui-monospace, SFMono-Regular, Consolas, monospace;
    color: #c8d0e0;
    white-space: pre-wrap;
    word-break: break-word;
  }
  @media (max-width: 760px) {
    #app { grid-template-columns: 1fr; }
    aside { max-height: 40vh; }
    main { padding: 18px; }
  }
</style>
</head>
<body>
<div id="app">
  <aside>
    <div class="brand">EduPage <span>Curriculum</span></div>
    <input id="search" type="search" placeholder="Filter plans..." autocomplete="off">
    <nav id="plans"></nav>
    <div id="status">Loading...</div>
  </aside>
  <main>
    <header id="plan-header"><h1>Select a plan</h1></header>
    <div id="topics"></div>
  </main>
</div>
<div id="modal" class="hidden">
  <div class="sheet">
    <div class="sheet-head">
      <span id="modal-title">Material</span>
      <button id="modal-close" aria-label="Close">&times;</button>
    </div>
    <pre id="modal-body"></pre>
  </div>
</div>
<script>
  const $ = (selector) => document.querySelector(selector);
  const TYPE_LABELS = { 0: "Test", 1: "Presentation", 2: "Homework", 3: "Project", 4: "Exam" };
  let plans = [];
  let current = null;
  let filter = "";

  const escapeHtml = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  })[char]);

  async function getJson(url) {
    const response = await fetch(url);
    if (!response.ok) {
      throw new Error((await response.text()) || response.statusText);
    }
    return response.json();
  }

  function renderPlans() {
    const query = filter.toLowerCase();
    const visible = plans.filter((plan) => {
      if (!query) return true;
      return `${plan.subject ?? ""} ${plan.class_name ?? ""} ${plan.plan_id}`.toLowerCase().includes(query);
    });

    $("#plans").innerHTML = "";
    for (const plan of visible) {
      const button = document.createElement("button");
      button.dataset.id = plan.plan_id;
      if (current && String(plan.plan_id) === String(current.plan_id)) {
        button.classList.add("active");
      }
      button.innerHTML = `<span class="subject">${escapeHtml(plan.subject || "Plan " + plan.plan_id)}</span>
        <span class="sub">${escapeHtml(plan.class_name || "")}${plan.teachers && plan.teachers.length ? " &middot; " + escapeHtml(plan.teachers.join(", ")) : ""}</span>`;
      button.addEventListener("click", () => openPlan(plan.plan_id));
      $("#plans").append(button);
    }
  }

  async function openPlan(planId) {
    $("#topics").innerHTML = '<p class="muted">Loading topics...</p>';
    try {
      current = await getJson(`/api/plan?id=${encodeURIComponent(planId)}`);
      renderPlans();
      renderPlan();
    } catch (error) {
      $("#topics").innerHTML = `<p class="muted">Could not load plan: ${escapeHtml(error.message)}</p>`;
    }
  }

  function lessonText(topic) {
    const parts = [];
    if (topic.taught_lessons != null || topic.planned_lessons != null) {
      parts.push(`${topic.taught_lessons ?? 0}/${topic.planned_lessons ?? "?"} lessons`);
    }
    if (topic.last_taught) parts.push(`last ${topic.last_taught}`);
    return parts.join(" &middot; ");
  }

  function renderPlan() {
    const plan = plans.find((item) => String(item.plan_id) === String(current.plan_id)) || {};
    const { taught, total } = current.stats;
    const percent = total ? Math.round((taught / total) * 100) : 0;

    $("#plan-header").innerHTML = `
      <div>
        <h1>${escapeHtml(plan.subject || "Plan " + current.plan_id)}</h1>
        <p class="muted">${escapeHtml(plan.class_name || "")}${plan.teachers && plan.teachers.length ? " &middot; " + escapeHtml(plan.teachers.join(", ")) : ""}</p>
      </div>
      <div class="progress">
        <div class="bar"><span style="width:${percent}%"></span></div>
        <span class="muted">${taught}/${total} topics taught</span>
      </div>`;

    const query = filter.toLowerCase();
    const chapters = Object.fromEntries((current.chapters || []).map((chapter) => [String(chapter.chapter_id), chapter]));
    const topics = current.topics.filter((topic) => {
      if (!query) return true;
      const names = [topic.name, ...topic.materials.map((material) => material.name || "")];
      return names.some((name) => String(name).toLowerCase().includes(query));
    });

    const container = $("#topics");
    container.innerHTML = "";

    if (topics.length === 0) {
      container.innerHTML = '<p class="muted">Nothing matches the filter.</p>';
      return;
    }

    let previousChapter = null;
    for (const topic of topics) {
      const chapterId = topic.chapter_id == null ? "" : String(topic.chapter_id);
      if (chapterId && chapterId !== previousChapter && chapters[chapterId]) {
        const heading = document.createElement("h2");
        heading.className = "chapter";
        heading.textContent = chapters[chapterId].name || `Chapter ${chapterId}`;
        container.append(heading);
      }
      previousChapter = chapterId;
      container.append(topicElement(topic));
    }
  }

  function topicElement(topic) {
    const article = document.createElement("article");
    article.className = `topic ${topic.done ? "done" : "todo"}`;

    const head = document.createElement("button");
    head.className = "topic-head";
    const materialCount = topic.materials.length;
    head.innerHTML = `<span class="dot"></span>
      <span class="name">${escapeHtml(topic.name)}</span>
      <span class="meta">${lessonText(topic)}${materialCount ? (lessonText(topic) ? " &middot; " : "") + materialCount + " material(s)" : ""}</span>`;
    article.append(head);

    if (!materialCount) {
      return article;
    }

    const body = document.createElement("div");
    body.className = "materials hidden";

    for (const material of topic.materials) {
      const row = document.createElement("div");
      row.className = "material";
      const label = TYPE_LABELS[material.material_type] || material.kind || "Material";
      row.innerHTML = `<span class="badge">${escapeHtml(label)}</span>
        <span class="mname">${escapeHtml(material.name || "(untitled)")}</span>`;

      if (material.object_id && material.kind === "test") {
        const open = document.createElement("button");
        open.textContent = "View data";
        open.addEventListener("click", () => openMaterial(material));
        row.append(open);

        const download = document.createElement("button");
        download.textContent = "Download";
        download.addEventListener("click", () =>
          downloadMaterial(material, row, download));
        row.append(download);
      }

      body.append(row);
    }

    head.addEventListener("click", () => body.classList.toggle("hidden"));
    article.append(body);
    return article;
  }

  async function openMaterial(material) {
    $("#modal").classList.remove("hidden");
    $("#modal-title").textContent = material.name || "Material";
    $("#modal-body").textContent = "Loading...";

    try {
      const data = await getJson(`/api/material?id=${encodeURIComponent(material.object_id)}`);
      $("#modal-body").textContent = JSON.stringify(data, null, 2);
    } catch (error) {
      $("#modal-body").textContent = `Could not load material: ${error.message}`;
    }
  }

  async function downloadMaterial(material, row, button) {
    button.disabled = true;
    button.textContent = "Checking...";

    try {
      const files = await getJson(
        `/api/material-files?id=${encodeURIComponent(material.object_id)}`);

      if (!files.length) {
        button.textContent = "No file";
        return;
      }

      if (files.length === 1) {
        triggerDownload(fileUrl(material.object_id, files[0].index));
        button.textContent = "Download";
        button.disabled = false;
        return;
      }

      const list = document.createElement("div");
      list.className = "file-list";
      list.textContent = "Files: ";
      for (const file of files) {
        const link = document.createElement("a");
        link.href = fileUrl(material.object_id, file.index);
        link.textContent = file.name || `File ${file.index + 1}`;
        list.append(link);
      }

      row.append(list);
      button.remove();
    } catch (error) {
      button.textContent = "Download failed";
      button.title = error.message;
      button.disabled = false;
    }
  }

  function fileUrl(objectId, index) {
    return `/api/file?id=${encodeURIComponent(objectId)}&index=${index}`;
  }

  function triggerDownload(url) {
    const link = document.createElement("a");
    link.href = url;
    document.body.append(link);
    link.click();
    link.remove();
  }

  function closeModal() {
    $("#modal").classList.add("hidden");
  }

  $("#modal-close").addEventListener("click", closeModal);
  $("#modal").addEventListener("click", (event) => {
    if (event.target === $("#modal")) closeModal();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeModal();
  });
  $("#search").addEventListener("input", (event) => {
    filter = event.target.value;
    renderPlans();
    if (current) renderPlan();
  });

  (async () => {
    try {
      plans = await getJson("/api/plans");
      $("#status").textContent = `${plans.length} plan(s) available`;
      renderPlans();
      if (plans.length) await openPlan(plans[0].plan_id);
      else $("#topics").innerHTML = '<p class="muted">This account has no subject plans.</p>';
    } catch (error) {
      $("#status").textContent = "Failed to load plans";
      $("#topics").innerHTML = `<p class="muted">${escapeHtml(error.message)}</p>`;
    }
  })();
</script>
</body>
</html>
"""


def probe_plan_browser(edupage: Edupage) -> None:
    """Dump raw PlanBrowser/Standards responses so the shape can be inspected."""

    base_url = f"https://{edupage.subdomain}.edupage.org"

    def request(method: str, path: str, body: str = "") -> str:
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        url = path if path.startswith("http") else base_url + path

        if method == "GET":
            response = edupage.session.get(url, headers=headers)
        else:
            response = edupage.session.post(url, data=body, headers=headers)

        return response.text

    def describe(name: str, raw: str) -> dict | None:
        (out_dir / f"{name}.txt").write_text(raw, encoding="utf-8")

        try:
            decoded = RequestData.decode_response(raw)
        except Exception:
            decoded = raw

        try:
            payload = json.loads(decoded)
        except json.JSONDecodeError:
            print(f"  {name}: not JSON ({len(raw)} bytes)")
            print(f"    {decoded.strip()[:300]!r}")
            return None

        if isinstance(payload, list):
            print(f"  {name}: JSON list, {len(payload)} item(s)")
            if payload:
                print(f"    first: {json.dumps(payload[0], ensure_ascii=False)[:300]}")
            return None

        print(f"  {name}: JSON dict ({len(raw)} bytes), keys={list(payload.keys())}")

        for key in ("formurl", "elemid", "subjectid", "cmd", "showMore"):
            if key in payload:
                print(f"    {key}={payload[key]!r}")

        shapes = []
        for key, value in payload.items():
            if isinstance(value, list):
                shape = f"list[{len(value)}]"
                if value and isinstance(value[0], dict):
                    shape += f" first-keys={list(value[0].keys())[:10]}"
            elif isinstance(value, dict):
                shape = f"dict{{{', '.join(list(value)[:10])}}}"
            else:
                shape = type(value).__name__
            shapes.append(f"{key}={shape}")

        print("    shapes: " + " | ".join(shapes))

        return payload

    out_dir = Path(tempfile.gettempdir()) / "edupage-plan-debug"
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"\nRaw curriculum diagnostics (saved to {out_dir}):")

    plan_browser = "/elearning/?cmd=PlanBrowser&akcia=getData"
    cases = {
        "planbrowser-empty": ({}),
        "planbrowser-planid": ({"planid": 2468}),
        "planbrowser-filters": (
            {"planid": 2468, "predmetid": -6, "triedaid": -22, "ed": ""}
        ),
    }

    shells = {}
    for name, form in cases.items():
        try:
            body = RequestData.encode_request_body(form)
            payload = describe(name, request("POST", plan_browser, body))
        except Exception as error:
            print(f"  {name}: request failed: {error}")
            continue

        if isinstance(payload, dict) and payload.get("formurl"):
            shells[name] = payload

    for name, shell in shells.items():
        formurl = shell["formurl"]
        elemid = shell.get("elemid")

        widget_cases = {
            "standards-get": ("GET", ""),
            "standards-post": ("POST", ""),
            "standards-action": (
                "POST",
                RequestData.encode_request_body({f"ak_{elemid}": "getData"}),
            ),
        }

        for widget_name, (method, body) in widget_cases.items():
            try:
                describe(
                    f"{name}-{widget_name}",
                    request(method, formurl, body),
                )
            except Exception as error:
                print(f"  {name}-{widget_name}: request failed: {error}")

    if not shells:
        print("  no formurl in any PlanBrowser response")

    print()


def main() -> int:
    args = parse_args()

    edupage = login(args)
    if edupage is None:
        return 1

    print("Loading subject plans...")

    if args.debug:
        probe_plan_browser(edupage)

    plans = edupage.get_plans()

    if not plans:
        print("EduPage returned no course list for this account.", file=sys.stderr)

        if not args.debug:
            probe_plan_browser(edupage)

        print(
            "If the response above looks like a course list, send me the dumped "
            "files so the parser can be adapted.",
            file=sys.stderr,
        )
        edupage.logout()
        return 1

    print(f"Found {len(plans)} plan(s).")

    handler = build_handler(edupage, plans)

    try:
        server = ThreadingHTTPServer((args.host, args.port), handler)
    except OSError as error:
        print(f"Could not start the server on {args.host}:{args.port}: {error}", file=sys.stderr)
        edupage.logout()
        return 1

    url = f"http://{args.host}:{args.port}/"
    print(f"Serving curriculum at {url} (Ctrl+C to stop)")

    if not args.no_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping...")
    finally:
        server.server_close()
        edupage.logout()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())