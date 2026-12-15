"""Optional desktop and CLI front end over the existing public CapWiki commands."""
from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading

from capwiki.config.paths import InstancePaths

SKILLS = Path(__file__).parent / "assets" / "skills"
GUIDE = Path(__file__).parent / "assets" / "companion-guide.md"
CLIENTS = ("generic", "codex", "antigravity", "cursor", "opencode", "claude_code", "gemini_cli")
MODES = {
    "route": "Find skills", "plan": "Plan a workflow", "explicit": "Read skill",
    "catalog": "Search catalogs", "graph": "Explore Graphify",
    "stats": "Memory and suggestions", "doctor": "Diagnostics",
}

class CompanionError(RuntimeError):
    pass

def build_command(paths: InstancePaths, mode: str, query: str, client: str,
                  *, context="", requested=(), excluded=()) -> list[str]:
    if mode not in MODES or client not in CLIENTS:
        raise ValueError("Unsupported operation or client")
    query = query.strip()
    if mode not in {"stats", "doctor"} and not query:
        raise ValueError("Enter a query or skill identifier")
    if query.startswith("-"):
        raise ValueError("Query must not begin with a dash")
    command = [sys.executable, "-B", "-m", "capwiki.cli.main", "--instance", str(paths.root)]
    if mode in {"route", "plan"}:
        command += ["search", query, "--json", "--scope=" + ("plan" if mode == "plan" else "task"),
                    "--client=" + client, "--context=" + context]
        command += ["--requested=" + name.strip() for name in requested if name.strip()]
        command += ["--excluded=" + name.strip() for name in excluded if name.strip()]
    elif mode == "explicit":
        command += ["read-skill", query, "--client=" + client]
    elif mode == "catalog":
        command += ["query-library", query, "--json"]
    elif mode == "graph":
        command += ["graph", "query", query]
    elif mode == "stats":
        command += ["memory", "stats", "--suggest-promotions"]
    else:
        command += ["doctor"]
    return command

def execute(command: list[str], mode: str) -> dict:
    try:
        proc = subprocess.run(command, shell=False, capture_output=True, encoding="utf-8",
                              errors="replace", timeout=90,
                              env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CompanionError(str(exc)) from exc
    if proc.returncode:
        raise CompanionError(f"Command exited {proc.returncode}: {proc.stderr.strip() or proc.stdout.strip()}")
    if mode == "graph":
        return {"graph_output": proc.stdout}
    try:
        result = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise CompanionError("Invalid JSON response: " + proc.stdout[:1000]) from exc
    if not isinstance(result, dict):
        raise CompanionError("Unexpected response structure")
    return result

def summarize(result: dict) -> str:
    lines = []
    if "retrieval_mode" in result:
        lines.append("Retrieval: " + str(result["retrieval_mode"]))
    if "items" in result:
        lines.append("Candidates (not proof of use):")
        for item in result["items"]:
            lines.append(f"- {item.get('name', '')}: {item.get('reason') or item.get('description', '')}")
        if not result["items"]:
            lines.append("No matching candidates.")
    lines.append("\nFull response:\n" + json.dumps(result, indent=2, ensure_ascii=False))
    return "\n".join(lines)

def open_path(path: Path):
    if not path.exists():
        raise CompanionError("Path not found: " + str(path))
    if os.name == "nt":
        os.startfile(str(path))
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)], shell=False)

def gui(paths: InstancePaths) -> int:
    import tkinter as tk
    from tkinter import ttk, messagebox

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        raise CompanionError('No graphical display available; use a CLI mode or capwiki ui') from exc
    root.title("CapWiki Companion")
    root.geometry("1000x720")
    root.minsize(720, 520)
    body = ttk.Frame(root, padding=18)
    body.pack(fill="both", expand=True)
    ttk.Label(body, text="CapWiki Companion", font=("TkDefaultFont", 20, "bold")).pack(anchor="w")
    ttk.Label(body, text=str(paths.root), wraplength=850).pack(anchor="w", pady=(2, 12))
    form = ttk.Frame(body)
    form.pack(fill="x")
    form.columnconfigure(1, weight=1)
    mode = tk.StringVar(value="route")
    client = tk.StringVar(value="generic")
    q, ctx, req, exc = (tk.StringVar() for _ in range(4))
    ttk.Label(form, text="Operation").grid(row=0, column=0, sticky="w")
    ttk.Combobox(form, textvariable=mode, values=list(MODES), state="readonly").grid(row=0, column=1, sticky="ew")
    ttk.Label(form, text="Client").grid(row=0, column=2, padx=8)
    ttk.Combobox(form, textvariable=client, values=CLIENTS, state="readonly").grid(row=0, column=3, sticky="ew")
    for row, label, var in ((1, "Task / ID", q), (2, "Context", ctx), (3, "Requested", req), (4, "Excluded", exc)):
        ttk.Label(form, text=label).grid(row=row, column=0, sticky="w", pady=4)
        ttk.Entry(form, textvariable=var).grid(row=row, column=1, columnspan=3, sticky="ew", pady=4)
    ttk.Label(body, text="Requests/exclusions are comma-separated. Context is optional.").pack(anchor="w", pady=6)
    controls = ttk.Frame(body)
    controls.pack(fill="x", pady=6)
    status = tk.StringVar(value="Ready")
    area = tk.Text(body, wrap="word", height=18, state="disabled")
    area.pack(fill="both", expand=True)
    messages = queue.Queue()

    def display(text):
        area.configure(state="normal")
        area.delete("1.0", "end")
        area.insert("1.0", text)
        area.configure(state="disabled")

    def worker(command, operation):
        try:
            messages.put((True, summarize(execute(command, operation))))
        except CompanionError as error:
            messages.put((False, str(error)))

    def run():
        operation = mode.get()
        try:
            command = build_command(paths, operation, q.get(), client.get(),
                                    context=ctx.get(), requested=req.get().split(","), excluded=exc.get().split(","))
        except ValueError as error:
            messagebox.showwarning("Input", str(error))
            return
        run_button.state(["disabled"])
        status.set("Running")
        threading.Thread(target=worker, args=(command, operation), daemon=True).start()

    def poll():
        try:
            ok, text = messages.get_nowait()
        except queue.Empty:
            pass
        else:
            display(text if ok else "ERROR\n" + text)
            status.set("Response received" if ok else "Failed")
            run_button.state(["!disabled"])
        root.after(100, poll)

    def copy():
        root.clipboard_clear()
        root.clipboard_append(area.get("1.0", "end-1c"))

    def open_safe(path):
        try:
            open_path(path)
        except (OSError, CompanionError) as error:
            messagebox.showerror("Open failed", str(error))

    run_button = ttk.Button(controls, text="Run", command=run)
    run_button.pack(side="left")
    ttk.Button(controls, text="Copy", command=copy).pack(side="left", padx=6)
    ttk.Button(controls, text="Open Wiki", command=lambda: open_safe(paths.wiki_dir)).pack(side="left")
    ttk.Button(controls, text="Guide", command=lambda: open_safe(GUIDE)).pack(side="left", padx=6)
    ttk.Button(controls, text="Guidance skills", command=lambda: open_safe(SKILLS)).pack(side="left")
    ttk.Label(body, textvariable=status).pack(anchor="w", pady=6)
    root.after(100, poll)
    root.mainloop()
    return 0

def run_companion(paths, args):
    try:
        if args.mode == "gui":
            try:
                return gui(paths)
            except (ImportError, OSError) as exc:
                raise CompanionError("Tk is unavailable; use a CLI mode or capwiki ui") from exc
        if args.mode in {"wiki", "guide", "skills"}:
            target = {"wiki": paths.wiki_dir, "guide": GUIDE, "skills": SKILLS}[args.mode]
            if args.as_json:
                print(json.dumps({"path": str(target)}))
            else:
                open_path(target)
            return 0
        data = execute(build_command(paths, args.mode, args.query, args.client,
                                     context=args.context, requested=args.requested, excluded=args.excluded), args.mode)
        print(json.dumps(data, ensure_ascii=True) if args.as_json else summarize(data))
        return 0
    except (ValueError, CompanionError, OSError) as exc:
        print(f"Companion error: {exc}", file=sys.stderr)
        return 1
