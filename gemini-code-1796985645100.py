#!/usr/bin/env python3
"""
PS-07 · RepoPulse (Repo Health Checker — High-Visibility Royal Violet Edition)
Complete standalone Python 3 web application (zero external dependencies).
Run: python repopulse_violet_app.py
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

HOST = "127.0.0.1"
PORT = 8080
SIZE_LIMIT_BYTES = 1024 * 1024  # 1 MB


# ==================== PYTHON METADATA AUDIT ENGINE ====================

def format_bytes(num_bytes: int) -> str:
    if num_bytes <= 0:
        return "0 B"
    units = ["B", "KB", "MB", "GB"]
    val = float(num_bytes)
    idx = 0
    while val >= 1024.0 and idx < len(units) - 1:
        val /= 1024.0
        idx += 1
    return f"{int(val)} {units[idx]}" if idx == 0 else f"{val:.1f} {units[idx]}"


def analyze_entries(repo_name: str, entries: list[dict[str, Any]]) -> dict[str, Any]:
    """Zero-content metadata audit for missing baseline docs, .env paths, and oversized/cache files."""
    normalized: list[dict[str, Any]] = []
    for item in entries:
        raw_path = str(item.get("path", "")).lstrip("/")
        size = int(item.get("size", 0) or 0)
        if not raw_path or raw_path.startswith(".git/") or "/.git/" in raw_path:
            continue
        normalized.append({"path": raw_path, "size": size})

    normalized.sort(key=lambda x: x["path"])
    root_files = {e["path"].lower() for e in normalized if "/" not in e["path"]}

    findings: list[dict[str, Any]] = []

    # 1. Baseline Root Docs
    if not any(f == "readme" or f.startswith("readme.") for f in root_files):
        findings.append({
            "id": "m-readme",
            "type": "doc",
            "sev": "warn",
            "penalty": 12,
            "title": "Missing README.md",
            "detail": "Root documentation missing",
        })
    if ".gitignore" not in root_files:
        findings.append({
            "id": "m-git",
            "type": "doc",
            "sev": "warn",
            "penalty": 12,
            "title": "Missing .gitignore",
            "detail": "Root ignore rules missing",
        })
    if not any(f == "license" or f.startswith("license.") for f in root_files):
        findings.append({
            "id": "m-lic",
            "type": "doc",
            "sev": "warn",
            "penalty": 6,
            "title": "Missing LICENSE",
            "detail": "Root license missing",
        })

    # 2. Exposed .env & Oversized Files
    for idx, f in enumerate(normalized):
        base = f["path"].rsplit("/", 1)[-1].lower()
        is_env = (
            (base == ".env" or base.startswith(".env."))
            and not base.endswith(".example")
            and not base.endswith(".sample")
        )
        if is_env:
            findings.append({
                "id": f"env-{idx}",
                "type": "env",
                "sev": "crit",
                "penalty": 30,
                "title": "Exposed .env Path",
                "detail": f["path"],
                "targetPath": f["path"],
            })
        if f["size"] > SIZE_LIMIT_BYTES:
            findings.append({
                "id": f"big-{idx}",
                "type": "big",
                "sev": "warn",
                "penalty": 15,
                "title": f"Oversized ({format_bytes(f['size'])})",
                "detail": f["path"],
                "targetPath": f["path"],
                "reclaimed": f["size"],
            })

    # 3. Tracked Cache / Vendor Directories
    for cache_dir in ("node_modules/", "__pycache__/", ".venv/"):
        hits = [f for f in normalized if cache_dir in f["path"]]
        if hits:
            total_cache = sum(h["size"] for h in hits)
            findings.append({
                "id": f"junk-{cache_dir}",
                "type": "big",
                "sev": "warn",
                "penalty": 10,
                "title": f"Tracked Cache ({cache_dir})",
                "detail": f"{len(hits)} files ({format_bytes(total_cache)})",
                "targetPrefix": cache_dir,
                "reclaimed": total_cache,
            })

    penalty = sum(item["penalty"] for item in findings)
    score = max(0, 100 - penalty)
    return {
        "repository": repo_name,
        "score": score,
        "files": normalized,
        "findings": findings,
    }


def scan_github_repo(repo_input: str) -> dict[str, Any]:
    cleaned = repo_input.strip()
    for prefix in ("https://github.com/", "http://github.com/"):
        if cleaned.lower().startswith(prefix):
            cleaned = cleaned[len(prefix):]
    cleaned = cleaned.removesuffix(".git").strip("/")
    parts = cleaned.split("/")
    if len(parts) < 2 or not parts[0] or not parts[1]:
        raise ValueError("Enter a valid GitHub repository as owner/repo or URL.")

    owner, repo = parts[0], parts[1]
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "RepoPulse-PS07-Python/1.0",
    }

    meta_req = urllib.request.Request(f"https://api.github.com/repos/{owner}/{repo}", headers=headers)
    with urllib.request.urlopen(meta_req, timeout=15) as resp:
        meta = json.loads(resp.read().decode("utf-8"))

    branch = meta.get("default_branch") or "main"
    tree_url = f"https://api.github.com/repos/{owner}/{repo}/git/trees/{urllib.parse.quote(branch)}?recursive=1"
    tree_req = urllib.request.Request(tree_url, headers=headers)
    with urllib.request.urlopen(tree_req, timeout=20) as resp:
        tree_data = json.loads(resp.read().decode("utf-8"))

    blobs = [
        {"path": node["path"], "size": int(node.get("size", 0) or 0)}
        for node in tree_data.get("tree", [])
        if node.get("type") == "blob"
    ]
    return analyze_entries(f"{owner}/{repo}", blobs)


def scan_local_directory(folder_path: str) -> dict[str, Any]:
    root = Path(folder_path).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        raise ValueError(f"Directory not found: {folder_path}")

    entries: list[dict[str, Any]] = []
    for current_root, dirs, files in os.walk(root):
        if ".git" in dirs:
            dirs.remove(".git")
        for fname in files:
            full_path = Path(current_root) / fname
            try:
                rel_path = full_path.relative_to(root).as_posix()
                size = full_path.stat().st_size
                entries.append({"path": rel_path, "size": size})
            except OSError:
                continue

    return analyze_entries(root.name, entries)


# ==================== EMBEDDED ROYAL VIOLET FRONTEND ====================

HTML_PAGE = r"""<!DOCTYPE html>
<html lang="en" data-theme="dark">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>PS-07 · RepoPulse — Python Royal Violet Edition</title>
<link rel="preconnect" href="https://fonts.googleapis.com" />
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@500;600;700;800&family=Space+Grotesk:wght@700&display=swap" rel="stylesheet" />
<style>
  :root {
    --bg: #000000;
    --text: #ffffff;
    --muted: #c8c5d0;
    --violet: #a838ff;
    --violet-btn: linear-gradient(135deg, #a020ff 0%, #7a1cf8 100%);
    --green: #4ade80;
    --red: #ff5242;
    --amber: #fbbf24;
    --glass: rgba(14, 11, 24, 0.92);
    --side-bg: rgba(10, 8, 18, 0.92);
    --box-bg: rgba(22, 18, 38, 0.92);
    --pill-bg: rgba(18, 15, 29, 0.85);
    --pill-active: #272040;
    --border-subtle: rgba(255, 255, 255, 0.14);
    --border-violet: rgba(168, 56, 255, 0.5);
    --modal-bg: #0e0b1a;
    --input-bg: #181329;
    --ease: cubic-bezier(0.22, 1, 0.36, 1);
  }

  html[data-theme="light"] {
    --bg: #f4f1fc;
    --text: #0f0a21;
    --muted: #3b3552;
    --violet: #7812e6;
    --violet-btn: linear-gradient(135deg, #8b22f5 0%, #6812d1 100%);
    --green: #15803d;
    --red: #dc2626;
    --amber: #b45309;
    --glass: rgba(255, 255, 255, 0.96);
    --side-bg: rgba(244, 240, 255, 0.98);
    --box-bg: #ffffff;
    --pill-bg: rgba(255, 255, 255, 0.92);
    --pill-active: #e6dcff;
    --border-subtle: rgba(15, 10, 33, 0.15);
    --border-violet: rgba(120, 18, 230, 0.4);
    --modal-bg: #ffffff;
    --input-bg: #efeaff;
  }

  *, *::before, *::after { box-sizing: border-box; }
  html { scroll-behavior: smooth; }

  html, body {
    margin: 0;
    padding: 0;
    width: 100%;
    min-height: 100%;
    background: var(--bg);
    color: var(--text);
    font-family: 'Inter', system-ui, -apple-system, sans-serif;
    overflow-x: hidden;
    overflow-y: auto;
    transition: background 0.35s ease, color 0.35s ease;
  }

  ::-webkit-scrollbar { width: 10px; height: 10px; }
  ::-webkit-scrollbar-track { background: var(--bg); }
  ::-webkit-scrollbar-thumb {
    background: rgba(168, 56, 255, 0.5);
    border-radius: 999px;
    border: 2px solid var(--bg);
  }

  .scroll-progress {
    position: fixed;
    top: 0;
    left: 0;
    height: 3px;
    width: 0%;
    background: linear-gradient(90deg, #7a1cf8, #a838ff, #e0aaff);
    z-index: 200;
  }

  .scroll-top-btn {
    position: fixed;
    right: 26px;
    bottom: 26px;
    z-index: 90;
    background: var(--violet-btn);
    color: #ffffff;
    border: 1px solid rgba(255, 255, 255, 0.25);
    border-radius: 999px;
    padding: 12px 20px;
    font-family: 'Inter', sans-serif;
    font-size: 15px;
    font-weight: 700;
    cursor: pointer;
    box-shadow: 0 10px 28px rgba(147, 18, 255, 0.45);
    opacity: 0;
    pointer-events: none;
    transform: translateY(14px);
    transition: opacity 0.25s ease, transform 0.25s ease;
  }
  .scroll-top-btn.visible { opacity: 1; pointer-events: auto; transform: translateY(0); }

  #starCanvas {
    position: fixed;
    inset: 0;
    width: 100%;
    height: 100%;
    z-index: 0;
    pointer-events: none;
  }

  .stage-viewport {
    position: relative;
    width: 100%;
    z-index: 1;
    display: flex;
    align-items: flex-start;
    justify-content: center;
    overflow: hidden;
  }

  #designStage {
    position: relative;
    width: 1672px;
    height: 941px;
    transform-origin: top center;
    flex-shrink: 0;
  }

  .sky-media {
    position: absolute;
    top: 0;
    left: 0;
    width: 1672px;
    height: 717px;
    pointer-events: none;
    z-index: 1;
    mix-blend-mode: screen;
  }
  html[data-theme="light"] .sky-media { mix-blend-mode: normal; opacity: 0.5; }
  #planetFallback { position: absolute; inset: 0; width: 100%; height: 100%; display: block; }

  .nav {
    position: absolute;
    top: 20px;
    left: 64px;
    right: 64px;
    height: 60px;
    z-index: 10;
    display: flex;
    align-items: center;
    justify-content: space-between;
  }

  .logo {
    display: flex;
    align-items: center;
    gap: 12px;
    font-family: 'Space Grotesk', sans-serif;
    font-weight: 700;
    font-size: 28px;
    letter-spacing: -0.02em;
    color: var(--text);
    text-decoration: none;
  }
  .logo-bolt {
    width: 42px;
    height: 42px;
    border-radius: 11px;
    background: radial-gradient(circle at 30% 20%, #b54cff, #6a0dad);
    display: grid;
    place-items: center;
    color: #fff;
    font-size: 22px;
    box-shadow: 0 0 22px rgba(147, 18, 255, 0.55);
  }

  .nav-menu {
    display: flex;
    align-items: center;
    gap: 6px;
    background: var(--pill-bg);
    border: 1.5px solid var(--border-subtle);
    backdrop-filter: blur(14px);
    padding: 6px 10px;
    border-radius: 999px;
  }
  .nav-link {
    background: transparent;
    border: none;
    color: var(--muted);
    font-family: 'Inter', sans-serif;
    font-size: 16.5px;
    font-weight: 700;
    padding: 9px 18px;
    border-radius: 999px;
    cursor: pointer;
    text-decoration: none;
    transition: color 0.2s, background 0.2s;
  }
  .nav-link:hover { color: var(--text); }
  .nav-link.active { background: var(--pill-active); color: var(--text); }

  .nav-right { display: flex; align-items: center; gap: 10px; }

  .user-pill {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    background: rgba(168, 56, 255, 0.18);
    border: 1.5px solid var(--border-violet);
    color: var(--text);
    padding: 10px 18px;
    border-radius: 999px;
    font-size: 15.5px;
    font-weight: 700;
  }
  .user-dot { width: 9px; height: 9px; border-radius: 50%; background: var(--green); box-shadow: 0 0 8px var(--green); }

  .btn-logout {
    background: rgba(255, 82, 66, 0.14);
    color: var(--red);
    border: 1.5px solid rgba(255, 82, 66, 0.45);
    border-radius: 999px;
    padding: 11px 20px;
    font-family: 'Inter', sans-serif;
    font-size: 15.5px;
    font-weight: 700;
    cursor: pointer;
  }
  .btn-logout:hover { background: var(--red); color: #ffffff; }

  .btn-violet {
    background: var(--violet-btn);
    color: #ffffff;
    border: none;
    border-radius: 999px;
    padding: 13px 26px;
    font-family: 'Inter', sans-serif;
    font-size: 16.5px;
    font-weight: 700;
    cursor: pointer;
    box-shadow: 0 0 24px rgba(160, 32, 255, 0.45), inset 0 1px 0 rgba(255, 255, 255, 0.28);
  }
  .btn-violet:hover { filter: brightness(1.1); transform: translateY(-1px); }

  .btn-dark {
    background: var(--pill-bg);
    color: var(--text);
    border: 1.5px solid var(--border-subtle);
    border-radius: 999px;
    padding: 12px 22px;
    font-family: 'Inter', sans-serif;
    font-size: 16px;
    font-weight: 700;
    cursor: pointer;
    text-decoration: none;
  }
  .btn-dark:hover { border-color: var(--violet); }

  .hero {
    position: absolute;
    top: 102px;
    left: 0;
    right: 0;
    z-index: 8;
    text-align: center;
    padding: 0 80px;
  }
  .hero-title {
    margin: 0;
    font-family: 'Space Grotesk', sans-serif;
    font-weight: 700;
    font-size: 76px;
    line-height: 1.03;
    letter-spacing: -0.035em;
  }
  .violet-grad {
    background: linear-gradient(95deg, #c77dff 0%, #9312ff 52%, #7c14e8 100%);
    -webkit-background-clip: text;
    -webkit-text-fill-color: transparent;
  }
  .hero-lede {
    margin: 12px auto 0;
    max-width: 920px;
    font-size: 19.5px;
    line-height: 1.48;
    color: var(--muted);
    font-weight: 600;
  }
  .hero-lede code {
    font-size: 18px;
    padding: 2px 8px;
    border-radius: 6px;
    background: rgba(147, 18, 255, 0.16);
    color: var(--text);
  }
  .hero-actions {
    margin-top: 18px;
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 14px;
    flex-wrap: wrap;
  }
  .quick-scan-bar {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    background: var(--pill-bg);
    border: 1.5px solid var(--border-violet);
    border-radius: 999px;
    padding: 5px 6px 5px 20px;
    backdrop-filter: blur(14px);
  }
  .quick-scan-bar input[type="text"] {
    background: transparent;
    border: none;
    color: var(--text);
    font-size: 16.5px;
    font-weight: 600;
    width: 340px;
    outline: none;
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  }

  .dash-glow-strip {
    position: absolute;
    left: 76px;
    top: 448px;
    width: 1520px;
    height: 140px;
    z-index: 6;
    pointer-events: none;
    mix-blend-mode: screen;
  }

  .dashboard-panel {
    position: absolute;
    left: 76px;
    top: 484px;
    width: 1520px;
    height: 457px;
    z-index: 9;
    background: var(--glass);
    backdrop-filter: blur(24px);
    -webkit-backdrop-filter: blur(24px);
    border: 2px solid var(--border-violet);
    border-bottom: 1.5px solid var(--border-subtle);
    border-radius: 20px 20px 0 0;
    box-shadow: 0 -12px 50px rgba(147, 18, 255, 0.2), inset 0 1px 0 rgba(216, 180, 254, 0.5);
    display: grid;
    grid-template-columns: 310px 1fr;
    overflow: hidden;
  }
  .dashboard-panel::before {
    content: "";
    position: absolute;
    top: 0;
    left: 6%;
    right: 6%;
    height: 3px;
    background: linear-gradient(90deg, transparent 0%, #a020ff 30%, #e0aaff 50%, #a020ff 70%, transparent 100%);
    box-shadow: 0 0 20px 3px rgba(160, 32, 255, 0.9);
    z-index: 12;
  }

  .dash-side {
    background: var(--side-bg);
    border-right: 1.5px solid var(--border-subtle);
    padding: 20px 18px;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
  }
  .side-brand {
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-weight: 800;
    font-size: 20px;
    padding: 2px 8px 14px;
    border-bottom: 1.5px solid var(--border-subtle);
  }
  .side-nav { display: flex; flex-direction: column; gap: 5px; margin-top: 12px; }
  .side-btn {
    background: transparent;
    border: none;
    color: var(--muted);
    font-size: 17px;
    font-weight: 700;
    padding: 10px 14px;
    border-radius: 10px;
    text-align: left;
    cursor: pointer;
    display: flex;
    align-items: center;
    justify-content: space-between;
  }
  .side-btn:hover { color: var(--text); background: rgba(147, 18, 255, 0.1); }
  .side-btn.active {
    background: linear-gradient(90deg, rgba(147, 18, 255, 0.26), rgba(147, 18, 255, 0.08));
    color: var(--text);
    border: 1.5px solid rgba(160, 32, 255, 0.4);
  }
  .side-sep { height: 1.5px; background: var(--border-subtle); margin: 6px 0; }
  .pro-card {
    background: linear-gradient(145deg, rgba(147, 18, 255, 0.18), var(--box-bg));
    border: 1.5px solid var(--border-violet);
    border-radius: 14px;
    padding: 13px 15px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-size: 16px;
  }
  .pro-pill {
    background: var(--violet-btn);
    color: #fff;
    border: none;
    border-radius: 999px;
    padding: 8px 16px;
    font-size: 15px;
    font-weight: 700;
    cursor: pointer;
  }

  .dash-main { padding: 20px 26px; display: flex; flex-direction: column; gap: 16px; }
  .dash-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-size: 17px;
    font-weight: 700;
    color: var(--muted);
    border-bottom: 1.5px solid var(--border-subtle);
    padding-bottom: 13px;
  }
  .wallet-chip {
    background: var(--box-bg);
    border: 1.5px solid var(--border-subtle);
    padding: 7px 16px;
    border-radius: 999px;
    color: var(--text);
    font-size: 16px;
    font-weight: 700;
    display: flex;
    align-items: center;
    gap: 9px;
  }
  .dash-grid { display: grid; grid-template-columns: 1.05fr 1.05fr 1.1fr; gap: 18px; }
  .d-box {
    background: var(--box-bg);
    border: 1.5px solid var(--border-subtle);
    border-radius: 16px;
    padding: 18px 20px;
  }
  .stat-block { margin-bottom: 18px; }
  .stat-block:last-child { margin-bottom: 0; }
  .stat-lbl { font-size: 16.5px; font-weight: 600; color: var(--muted); }
  .stat-row { display: flex; align-items: baseline; gap: 12px; margin-top: 6px; }
  .stat-num { font-family: 'Space Grotesk', sans-serif; font-size: 38px; font-weight: 700; color: var(--text); line-height: 1.1; }
  .delta-up { font-size: 17px; font-weight: 800; color: var(--green); }
  .delta-dn { font-size: 17px; font-weight: 800; color: var(--red); }

  .chart-head { display: flex; justify-content: space-between; align-items: center; font-size: 17.5px; font-weight: 800; margin-bottom: 12px; }
  .area-svg { width: 100%; height: 158px; display: block; overflow: visible; }
  .cal-head { display: flex; justify-content: space-between; font-size: 17.5px; font-weight: 800; margin-bottom: 4px; }
  .cal-sub { font-size: 15px; font-weight: 600; color: var(--muted); margin-bottom: 12px; }
  .metric-row { display: flex; justify-content: space-between; align-items: center; padding: 9px 0; border-bottom: 1.5px solid var(--border-subtle); font-size: 16.5px; font-weight: 600; }
  .metric-row:last-child { border-bottom: none; }
  .conn-row { margin-top: 10px; padding-top: 10px; border-top: 1.5px solid var(--border-subtle); font-size: 15.5px; font-weight: 600; color: var(--muted); display: flex; justify-content: space-between; }

  /* Extended Below-the-Fold Section */
  .extended-section { position: relative; z-index: 2; width: 100%; max-width: 1520px; margin: 26px auto 64px; padding: 0 24px; }
  .extended-card { background: var(--glass); backdrop-filter: blur(22px); border: 2px solid var(--border-violet); border-radius: 20px; padding: 28px 32px; box-shadow: 0 20px 55px rgba(0, 0, 0, 0.55); }
  .extended-header { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 14px; padding-bottom: 18px; margin-bottom: 22px; border-bottom: 1.5px solid var(--border-subtle); }
  .extended-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 24px; }
  .sub-panel { background: var(--box-bg); border: 1.5px solid var(--border-subtle); border-radius: 16px; padding: 20px 22px; }

  /* Auth Modal */
  .auth-backdrop { position: fixed; inset: 0; background: rgba(4, 2, 10, 0.84); backdrop-filter: blur(12px); z-index: 120; display: none; align-items: center; justify-content: center; padding: 24px; }
  .auth-backdrop.open { display: flex; }
  .auth-card { width: 100%; max-width: 450px; background: var(--modal-bg); color: var(--text); border: 2px solid var(--border-violet); border-radius: 22px; padding: 32px 30px; box-shadow: 0 24px 60px rgba(0, 0, 0, 0.75); position: relative; }
  .auth-close { position: absolute; top: 18px; right: 18px; width: 36px; height: 36px; border-radius: 50%; background: var(--input-bg); border: 1.5px solid var(--border-subtle); color: var(--text); font-size: 16px; font-weight: 800; cursor: pointer; }
  .auth-tabs { display: flex; gap: 8px; background: var(--input-bg); padding: 5px; border-radius: 999px; margin-bottom: 22px; }
  .auth-tab { flex: 1; border: none; background: transparent; color: var(--muted); padding: 10px 14px; border-radius: 999px; font-family: 'Inter', sans-serif; font-size: 15.5px; font-weight: 700; cursor: pointer; }
  .auth-tab.active { background: var(--violet-btn); color: #ffffff; }
  .auth-field { margin-bottom: 16px; }
  .auth-field label { display: block; font-size: 14.5px; font-weight: 700; color: var(--muted); margin-bottom: 6px; }
  .auth-field input { width: 100%; background: var(--input-bg); border: 1.5px solid var(--border-subtle); color: var(--text); padding: 12px 15px; border-radius: 12px; font-family: 'Inter', sans-serif; font-size: 16px; outline: none; }

  table { width: 100%; border-collapse: collapse; font-size: 16.5px; }
  th { text-align: left; color: var(--muted); font-size: 14.5px; font-weight: 800; text-transform: uppercase; letter-spacing: 0.05em; padding: 12px 10px; border-bottom: 1.5px solid var(--border-subtle); }
  td { padding: 13px 10px; border-bottom: 1px solid var(--border-subtle); font-weight: 500; }
  .badge-crit { color: var(--red); font-weight: 800; }
  .badge-warn { color: var(--amber); font-weight: 800; }
  .badge-ok   { color: var(--green); font-weight: 800; }

  @media (max-width: 900px), (orientation: portrait) {
    .stage-viewport { position: relative; display: block; overflow: visible; }
    #designStage { width: 100% !important; height: auto !important; transform: none !important; padding: 18px 18px 24px; }
    .sky-media { width: 100%; height: 320px; }
    .nav { position: relative; top: 0; left: 0; right: 0; height: auto; margin-bottom: 24px; flex-wrap: wrap; gap: 10px; }
    .nav-menu { display: none; }
    .hero { position: relative; top: 0; padding: 0; }
    .hero-title { font-size: 42px; }
    .quick-scan-bar { width: 100%; flex-wrap: wrap; border-radius: 16px; padding: 12px; }
    .quick-scan-bar input[type="text"] { width: 100%; }
    .dash-glow-strip { display: none; }
    .dashboard-panel { position: relative; left: 0; top: 0; width: 100%; height: auto; margin-top: 28px; border-radius: 18px; grid-template-columns: 1fr; }
    .dash-grid, .extended-grid { grid-template-columns: 1fr; }
  }
</style>
</head>
<body id="topAnchor">

<div class="scroll-progress" id="scrollProgress"></div>
<button type="button" class="scroll-top-btn" id="scrollTopBtn">↑ Scroll Up</button>
<canvas id="starCanvas"></canvas>

<div class="stage-viewport" id="stageViewport">
  <div id="designStage">
    <div class="sky-media">
      <canvas id="planetFallback" width="1672" height="717"></canvas>
    </div>

    <nav class="nav">
      <a href="#topAnchor" class="logo">
        <span class="logo-bolt">⚡</span>
        <span>RepoPulse · Python</span>
      </a>

      <div class="nav-menu">
        <button class="nav-link active" id="navHome">Home</button>
        <a href="#fullAuditSection" class="nav-link">Scroll Down ↓</a>
        <button class="nav-link" id="navBroken">Broken Demo</button>
        <button class="nav-link" id="navClean">Clean Demo</button>
        <button class="nav-link" id="navExport">Export JSON</button>
      </div>

      <div class="nav-right">
        <button class="btn-dark" id="soundToggle">🔊 Sound</button>
        <button class="btn-dark" id="themeToggle">☀ Light</button>

        <button class="btn-dark" id="btnOpenLogin">Log in</button>
        <button class="btn-violet" id="btnOpenSignup">Sign up</button>

        <span class="user-pill" id="userPill" style="display:none">
          <span class="user-dot"></span>
          <span id="userPillName">User</span>
        </span>
        <button class="btn-logout" id="btnLogout" style="display:none">Log out</button>
      </div>
    </nav>

    <header class="hero">
      <h1 class="hero-title">
        Audit &amp; Protect<br />
        Your <span class="violet-grad">Repositories</span>
      </h1>
      <p class="hero-lede">
        Python-powered zero-content metadata scanner. Flag missing root docs, oversized binaries, and exposed <code>.env</code> paths with <strong style="color:var(--text)">instant simulation</strong>.
      </p>

      <div class="hero-actions">
        <div class="quick-scan-bar">
          <input type="text" id="ghInput" value="https://github.com/AiNexus-Club/Synapse_7" placeholder="owner/repo or GitHub URL" />
          <button class="btn-violet" id="btnScanGh" style="padding:10px 24px">Scan Repo</button>
        </div>
        <button class="btn-dark" id="btnLocalPath">Scan Local Path</button>
        <a href="#fullAuditSection" class="btn-dark">Scroll Down ↓</a>
      </div>
    </header>

    <svg class="dash-glow-strip" viewBox="0 0 1520 140" preserveAspectRatio="none">
      <defs>
        <radialGradient id="topAura" cx="50%" cy="62%" r="50%">
          <stop offset="0%" stop-color="#b54cff" stop-opacity="0.72" />
          <stop offset="45%" stop-color="#8a14f0" stop-opacity="0.32" />
          <stop offset="100%" stop-color="#000000" stop-opacity="0" />
        </radialGradient>
      </defs>
      <ellipse cx="760" cy="74" rx="710" ry="62" fill="url(#topAura)" />
    </svg>

    <section class="dashboard-panel">
      <aside class="dash-side">
        <div>
          <div class="side-brand">
            <span>⚡ RepoPulse</span>
            <span style="font-size:15px;color:var(--violet)">PYTHON 3</span>
          </div>
          <div class="side-nav">
            <button class="side-btn active"><span>Dashboard</span><span>●</span></button>
            <a href="#fullAuditSection" class="side-btn" style="text-decoration:none"><span>Findings &amp; Fixes</span><span id="sideIssueBadge" style="color:var(--red);font-weight:800">7</span></a>
            <a href="#fullAuditSection" class="side-btn" style="text-decoration:none"><span>File Tree</span><span id="sideFileBadge">6</span></a>
            <button class="side-btn" id="sideSimAll"><span>Simulate All Fixes</span><span>✨</span></button>
            <div class="side-sep"></div>
            <button class="side-btn" id="sideGitignore"><span>Download .gitignore</span><span>↓</span></button>
            <button class="side-btn" id="sideExportMd"><span>Export Report (.md)</span><span>↓</span></button>
          </div>
        </div>

        <div class="pro-card">
          <div>
            <div style="font-weight:800;color:var(--text)">Python Backend</div>
            <div style="color:var(--muted);font-size:14.5px;margin-top:2px" id="statusMsg">Metadata-only mode</div>
          </div>
          <button class="pro-pill" id="btnResetSim">Reset</button>
        </div>
      </aside>

      <div class="dash-main">
        <div class="dash-top">
          <span>Repository Hygiene Dashboard &amp; Live Simulation</span>
          <div class="wallet-chip">
            <span style="width:11px;height:11px;border-radius:50%;background:var(--green);display:inline-block"></span>
            <span id="repoTitle">demo/messy-repo</span>
          </div>
        </div>

        <div class="dash-grid">
          <div class="d-box">
            <div class="stat-block">
              <div class="stat-lbl">Repository Health Score</div>
              <div class="stat-row">
                <span class="stat-num" id="kpiScore">32 / 100</span>
                <span class="delta-dn" id="kpiScoreDelta">Needs Cleanup</span>
              </div>
            </div>
            <div class="stat-block">
              <div class="stat-lbl">Tracked Footprint Size</div>
              <div class="stat-row">
                <span class="stat-num" id="kpiFootprint">14.6 MB</span>
                <span class="delta-up" id="kpiFileCount">6 files</span>
              </div>
            </div>
          </div>

          <div class="d-box">
            <div class="chart-head">
              <span>Hygiene &amp; Risk Curve</span>
              <span style="font-size:15px;color:var(--violet)">Live Simulation</span>
            </div>
            <svg class="area-svg" viewBox="0 0 380 158" preserveAspectRatio="none">
              <defs>
                <linearGradient id="violetArea" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stop-color="#a838ff" stop-opacity="0.65" />
                  <stop offset="100%" stop-color="#a838ff" stop-opacity="0.02" />
                </linearGradient>
              </defs>
              <line x1="0" y1="35" x2="380" y2="35" stroke="rgba(168,56,255,0.22)" stroke-dasharray="4 4" />
              <line x1="0" y1="80" x2="380" y2="80" stroke="rgba(168,56,255,0.22)" stroke-dasharray="4 4" />
              <line x1="0" y1="125" x2="380" y2="125" stroke="rgba(168,56,255,0.22)" stroke-dasharray="4 4" />
              <path id="chartFill" d="M 0,130 C 60,126 110,120 175,115 C 240,110 310,118 380,108 L 380,158 L 0,158 Z" fill="url(#violetArea)" />
              <path id="chartStroke" d="M 0,130 C 60,126 110,120 175,115 C 240,110 310,118 380,108" fill="none" stroke="#c06cff" stroke-width="3.5" />
            </svg>
          </div>

          <div class="d-box">
            <div class="cal-head">
              <span>Pre-Flight Audit Summary</span>
              <span style="color:var(--violet)">2026</span>
            </div>
            <div class="cal-sub">Scroll down to inspect &amp; simulate fixes</div>

            <div class="metric-row">
              <span>Exposed .env Secrets</span>
              <span id="kpiEnv" style="color:var(--red);font-weight:800">2 Critical</span>
            </div>
            <div class="metric-row">
              <span>Oversized &amp; Cache Files</span>
              <span id="kpiWarn" style="color:var(--amber);font-weight:800">2 Warnings</span>
            </div>
            <div class="metric-row">
              <span>Baseline Docs</span>
              <span id="kpiDocs" style="font-weight:800">0 / 3 Present</span>
            </div>

            <div class="conn-row">
              <span>Python Metadata Guard</span>
              <span style="color:var(--green);font-weight:800">● Active</span>
            </div>
          </div>
        </div>
      </div>
    </section>
  </div>
</div>

<!-- BELOW-THE-FOLD WORKSPACE -->
<section class="extended-section" id="fullAuditSection">
  <div class="extended-card">
    <div class="extended-header">
      <div>
        <h2 style="margin:0;font-family:'Space Grotesk',sans-serif;font-size:28px">
          Full Audit Findings &amp; Live Fix Simulator
        </h2>
        <div style="color:var(--muted);font-size:16px;margin-top:4px">
          Toggle checkboxes below to simulate remediation and watch your repository health score update live.
        </div>
      </div>
      <div style="display:flex;gap:10px;flex-wrap:wrap">
        <button class="btn-dark" id="extSimAll">Simulate All Fixes</button>
        <button class="btn-dark" id="extReset">Reset Simulation</button>
        <button class="btn-dark" id="extDlGitignore">Download .gitignore</button>
        <button class="btn-violet" id="extDlJson">Export JSON</button>
      </div>
    </div>

    <div class="extended-grid">
      <div class="sub-panel">
        <h3 style="margin:0 0 14px;font-size:20px">Detected Hygiene Issues</h3>
        <table>
          <thead>
            <tr>
              <th>Severity</th>
              <th>Issue &amp; Path</th>
              <th>Simulate Fix</th>
            </tr>
          </thead>
          <tbody id="inlineFindingsBody"></tbody>
        </table>
      </div>

      <div class="sub-panel">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;margin-bottom:14px">
          <h3 style="margin:0;font-size:20px">Scanned Repository Files</h3>
          <input
            type="text"
            id="inlineSearch"
            placeholder="Filter file path..."
            style="background:var(--input-bg);border:1.5px solid var(--border-subtle);color:var(--text);padding:8px 14px;border-radius:999px;font-size:15px;width:210px;outline:none"
          />
        </div>
        <div style="max-height:360px;overflow-y:auto">
          <table>
            <thead>
              <tr>
                <th>File Path</th>
                <th>Size</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody id="inlineFilesBody"></tbody>
          </table>
        </div>
      </div>
    </div>
  </div>
</section>

<!-- LOGIN / SIGN UP MODAL PAGE -->
<div class="auth-backdrop" id="authModal" role="dialog" aria-modal="true">
  <div class="auth-card">
    <button type="button" class="auth-close" id="authClose">✕</button>
    <div style="margin-bottom:18px">
      <div style="display:inline-flex;align-items:center;gap:8px;font-family:'Space Grotesk',sans-serif;font-weight:700;font-size:20px;margin-bottom:6px">
        <span style="color:var(--violet)">⚡</span> RepoPulse Account
      </div>
      <h2 style="margin:0 0 4px;font-size:24px" id="authHeading">Sign in to RepoPulse</h2>
      <p style="margin:0;color:var(--muted);font-size:15px">Save audit reports and session state.</p>
    </div>

    <div class="auth-tabs">
      <button type="button" class="auth-tab active" id="tabLogin">Log in</button>
      <button type="button" class="auth-tab" id="tabSignup">Sign up</button>
    </div>

    <form id="authForm">
      <div class="auth-field" id="nameFieldGroup" style="display:none">
        <label for="authName">Full Name</label>
        <input type="text" id="authName" placeholder="e.g. Dhruv Choudhary" />
      </div>
      <div class="auth-field">
        <label for="authEmail">Email Address</label>
        <input type="email" id="authEmail" required placeholder="you@domain.com" />
      </div>
      <div class="auth-field">
        <label for="authPass">Password</label>
        <input type="password" id="authPass" required placeholder="••••••••" />
      </div>
      <button type="submit" class="btn-violet" style="width:100%;margin-top:4px" id="authSubmitBtn">Log in</button>
    </form>

    <button type="button" class="btn-dark" id="btnDemoAuth" style="width:100%;margin-top:10px;text-align:center">
      Instant Demo Sign-In
    </button>
  </div>
</div>

<script>
const $ = (id) => document.getElementById(id);

/* Smooth Scroll Progress & Back-to-Top */
window.addEventListener('scroll', () => {
  const scrollTop = window.scrollY || document.documentElement.scrollTop;
  const docHeight = document.documentElement.scrollHeight - document.documentElement.clientHeight;
  $('scrollProgress').style.width = `${docHeight > 0 ? Math.min(100, Math.round((scrollTop / docHeight) * 100)) : 0}%`;
  $('scrollTopBtn').classList.toggle('visible', scrollTop > 220);
}, { passive: true });
$('scrollTopBtn').addEventListener('click', () => window.scrollTo({ top: 0, behavior: 'smooth' }));

/* Login / Sign Up / Log Out */
const AUTH_KEY = 'repopulse_python_user';
function syncAuthUI() {
  const saved = localStorage.getItem(AUTH_KEY);
  if (saved) {
    const user = JSON.parse(saved);
    $('btnOpenLogin').style.display = 'none';
    $('btnOpenSignup').style.display = 'none';
    $('userPill').style.display = 'inline-flex';
    $('btnLogout').style.display = 'inline-block';
    $('userPillName').textContent = user.name || user.email.split('@')[0];
  } else {
    $('btnOpenLogin').style.display = 'inline-block';
    $('btnOpenSignup').style.display = 'inline-block';
    $('userPill').style.display = 'none';
    $('btnLogout').style.display = 'none';
  }
}
function openAuthModal(mode = 'login') {
  const isSignup = mode === 'signup';
  $('tabLogin').classList.toggle('active', !isSignup);
  $('tabSignup').classList.toggle('active', isSignup);
  $('nameFieldGroup').style.display = isSignup ? 'block' : 'none';
  $('authHeading').textContent = isSignup ? 'Create your RepoPulse account' : 'Sign in to RepoPulse';
  $('authSubmitBtn').textContent = isSignup ? 'Create Account' : 'Log in';
  $('authModal').classList.add('open');
}
$('btnOpenLogin').addEventListener('click', () => openAuthModal('login'));
$('btnOpenSignup').addEventListener('click', () => openAuthModal('signup'));
$('tabLogin').addEventListener('click', () => openAuthModal('login'));
$('tabSignup').addEventListener('click', () => openAuthModal('signup'));
$('authClose').addEventListener('click', () => $('authModal').classList.remove('open'));
$('authForm').addEventListener('submit', (e) => {
  e.preventDefault();
  const email = $('authEmail').value.trim();
  const displayName = $('authName').value.trim() || email.split('@')[0];
  localStorage.setItem(AUTH_KEY, JSON.stringify({ name: displayName, email }));
  $('authModal').classList.remove('open');
  syncAuthUI();
  sfx.success();
  $('statusMsg').textContent = `Logged in as ${displayName}`;
});
$('btnDemoAuth').addEventListener('click', () => {
  localStorage.setItem(AUTH_KEY, JSON.stringify({ name: 'Dhruv C.', email: 'dhruv@repopulse.dev' }));
  $('authModal').classList.remove('open');
  syncAuthUI();
  sfx.success();
  $('statusMsg').textContent = 'Logged in as Dhruv C.';
});
$('btnLogout').addEventListener('click', () => {
  localStorage.removeItem(AUTH_KEY);
  syncAuthUI();
  sfx.logout();
  $('statusMsg').textContent = 'Logged out · Guest mode';
});
syncAuthUI();

/* Web Audio Sound Effects */
let soundEnabled = true, audioCtx = null;
function playTone(freq, duration = 0.08, type = 'sine', gainVal = 0.055, delay = 0) {
  if (!soundEnabled) return;
  if (!audioCtx) {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (Ctx) audioCtx = new Ctx();
  }
  if (!audioCtx) return;
  if (audioCtx.state === 'suspended') audioCtx.resume().catch(() => {});
  const now = audioCtx.currentTime + delay;
  const osc = audioCtx.createOscillator(), gain = audioCtx.createGain();
  osc.type = type;
  osc.frequency.setValueAtTime(freq, now);
  gain.gain.setValueAtTime(0.0001, now);
  gain.gain.exponentialRampToValueAtTime(gainVal, now + 0.012);
  gain.gain.exponentialRampToValueAtTime(0.0001, now + duration);
  osc.connect(gain);
  gain.connect(audioCtx.destination);
  osc.start(now);
  osc.stop(now + duration + 0.02);
}
const sfx = {
  click: () => playTone(620, 0.06, 'triangle', 0.05),
  scan: () => { playTone(440, 0.09, 'sine', 0.055, 0); playTone(660, 0.11, 'sine', 0.055, 0.07); },
  success: () => { playTone(523.25, 0.11, 'triangle', 0.06, 0); playTone(659.25, 0.11, 'triangle', 0.06, 0.08); playTone(783.99, 0.16, 'triangle', 0.07, 0.16); },
  alert: () => { playTone(220, 0.15, 'sawtooth', 0.045, 0); playTone(185, 0.2, 'sawtooth', 0.045, 0.13); },
  logout: () => { playTone(520, 0.09, 'sine', 0.05, 0); playTone(360, 0.14, 'sine', 0.05, 0.08); }
};
$('soundToggle').addEventListener('click', () => {
  soundEnabled = !soundEnabled;
  $('soundToggle').textContent = soundEnabled ? '🔊 Sound' : '🔇 Muted';
  if (soundEnabled) sfx.click();
});

/* Theme & Stage Scaling */
let currentTheme = 'dark';
$('themeToggle').addEventListener('click', () => {
  currentTheme = currentTheme === 'dark' ? 'light' : 'dark';
  document.documentElement.setAttribute('data-theme', currentTheme);
  $('themeToggle').textContent = currentTheme === 'dark' ? '☀ Light' : '☾ Dark';
  drawStaticStarfield();
  drawPlanetHorizon();
});

function fitDesignStage() {
  const stage = $('designStage'), viewport = $('stageViewport');
  const vw = window.innerWidth, vh = window.innerHeight;
  if (vw <= 900 || vh > vw) { stage.style.transform = ''; viewport.style.height = ''; return; }
  const scale = Math.min(vw / 1672, vh / 941);
  stage.style.transform = `scale(${scale})`;
  viewport.style.height = `${Math.round(941 * scale)}px`;
}
window.addEventListener('resize', fitDesignStage);
fitDesignStage();

/* Starfield & Planet Horizon Canvas */
const starCanvas = $('starCanvas'), sCtx = starCanvas.getContext('2d');
let stars = [];
function initStars() {
  starCanvas.width = window.innerWidth;
  starCanvas.height = window.innerHeight;
  stars = Array.from({ length: 160 }, () => ({
    x: Math.random() * starCanvas.width,
    y: Math.random() * starCanvas.height * 0.72,
    r: Math.random() * 1.45 + 0.4,
    a: Math.random() * 0.65 + 0.25,
    tint: Math.random() > 0.72 ? '#d8b4fe' : '#ffffff'
  }));
}
function drawStaticStarfield() {
  sCtx.clearRect(0, 0, starCanvas.width, starCanvas.height);
  if (currentTheme === 'light') return;
  for (const s of stars) {
    sCtx.globalAlpha = s.a;
    sCtx.fillStyle = s.tint;
    sCtx.beginPath();
    sCtx.arc(s.x, s.y, s.r, 0, Math.PI * 2);
    sCtx.fill();
  }
  sCtx.globalAlpha = 1;
}
function drawPlanetHorizon() {
  const c = $('planetFallback'), ctx = c.getContext('2d');
  const w = c.width, h = c.height, cx = w * 0.5, cy = -1120, R = 1435;
  ctx.clearRect(0, 0, w, h);
  const aura = ctx.createRadialGradient(cx, cy, R - 30, cx, cy, R + 210);
  aura.addColorStop(0, 'rgba(147, 18, 255, 0.92)');
  aura.addColorStop(0.22, 'rgba(168, 56, 255, 0.55)');
  aura.addColorStop(0.55, 'rgba(104, 14, 196, 0.20)');
  aura.addColorStop(1, 'rgba(0, 0, 0, 0)');
  ctx.fillStyle = aura;
  ctx.fillRect(0, 0, w, h);
  ctx.save();
  ctx.beginPath();
  ctx.arc(cx, cy, R, 0, Math.PI * 2);
  ctx.fillStyle = currentTheme === 'dark' ? '#04020a' : '#e6dcff';
  ctx.fill();
  ctx.lineWidth = 10;
  ctx.strokeStyle = 'rgba(168, 56, 255, 0.65)';
  ctx.stroke();
  ctx.restore();
}
initStars(); drawStaticStarfield(); drawPlanetHorizon();

/* Backend-Connected Audit State */
let auditState = { repository: 'demo/messy-repo', score: 32, files: [], findings: [] };
let simulatedFixes = new Set();

function formatBytes(bytes) {
  if (!bytes) return '0 B';
  const k = 1024, sizes = ['B', 'KB', 'MB', 'GB'];
  const i = Math.floor(Math.log(bytes) / Math.log(k));
  return (bytes / Math.pow(k, i)).toFixed(i === 0 ? 0 : 1) + ' ' + sizes[i];
}
function escapeHtml(str) {
  return str.replace(/[&<>"']/g, (m) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[m]));
}

function renderDashboard() {
  const active = auditState.findings.filter((f) => !simulatedFixes.has(f.id));
  const penalty = active.reduce((s, f) => s + f.penalty, 0);
  const score = Math.max(0, 100 - penalty);
  const envCount = active.filter((f) => f.type === 'env').length;
  const warnCount = active.filter((f) => f.type === 'big').length;
  const docsPresent = 3 - active.filter((f) => f.type === 'doc').length;
  const reclaimed = auditState.findings.filter((f) => simulatedFixes.has(f.id) && f.reclaimed).reduce((a, b) => a + b.reclaimed, 0);
  const totalBytes = Math.max(0, auditState.files.reduce((a, b) => a + b.size, 0) - reclaimed);

  $('repoTitle').textContent = auditState.repository;
  $('kpiScore').textContent = `${score} / 100`;
  $('kpiScoreDelta').textContent = score >= 80 ? 'Ready for Release' : 'Needs Cleanup';
  $('kpiScoreDelta').className = score >= 80 ? 'delta-up' : 'delta-dn';
  $('kpiFootprint').textContent = formatBytes(totalBytes);
  $('kpiFileCount').textContent = `${auditState.files.length} files`;
  $('kpiEnv').textContent = `${envCount} Critical`;
  $('kpiWarn').textContent = `${warnCount} Warnings`;
  $('kpiDocs').textContent = `${docsPresent} / 3 Present`;
  $('sideIssueBadge').textContent = active.length;
  $('sideFileBadge').textContent = auditState.files.length;

  const endY = Math.round(145 - (score / 100) * 125);
  const midY = Math.round((130 + endY) / 2);
  $('chartStroke').setAttribute('d', `M 0,130 C 75,126 145,${midY} 225,${midY - 8} C 295,${endY + 12} 340,${endY + 4} 380,${endY}`);
  $('chartFill').setAttribute('d', `M 0,130 C 75,126 145,${midY} 225,${midY - 8} C 295,${endY + 12} 340,${endY + 4} 380,${endY} L 380,158 L 0,158 Z`);

  const fBody = $('inlineFindingsBody');
  fBody.innerHTML = !auditState.findings.length
    ? `<tr><td colspan="3" class="badge-ok">All baseline, size, and .env checks passed!</td></tr>`
    : auditState.findings.map((f) => {
        const fixed = simulatedFixes.has(f.id);
        const cls = fixed ? 'badge-ok' : f.sev === 'crit' ? 'badge-crit' : 'badge-warn';
        return `<tr>
          <td><span class="${cls}">${fixed ? 'FIXED' : f.sev.toUpperCase()}</span></td>
          <td><strong>${escapeHtml(f.title)}</strong><div style="font-size:14.5px;color:var(--muted);font-family:monospace">${escapeHtml(f.detail)}</div></td>
          <td><input type="checkbox" class="sim-cb" style="width:20px;height:20px;cursor:pointer" ${fixed ? 'checked' : ''} data-id="${f.id}"></td>
        </tr>`;
      }).join('');

  fBody.querySelectorAll('.sim-cb').forEach((cb) => {
    cb.addEventListener('change', (e) => {
      if (e.target.checked) { simulatedFixes.add(e.target.dataset.id); sfx.success(); }
      else { simulatedFixes.delete(e.target.dataset.id); sfx.click(); }
      renderDashboard();
    });
  });

  const q = $('inlineSearch').value.trim().toLowerCase();
  const rows = auditState.files.filter((f) => !q || f.path.toLowerCase().includes(q));
  $('inlineFilesBody').innerHTML = rows.map((f) => {
    const base = f.path.split('/').pop().toLowerCase();
    const isEnv = (base === '.env' || base.startsWith('.env.')) && !base.endsWith('.example');
    const isFixed = auditState.findings.some((item) => simulatedFixes.has(item.id) && (item.targetPath === f.path || (item.targetPrefix && f.path.includes(item.targetPrefix))));
    let cls = 'badge-ok', lbl = 'CLEAN';
    if (isFixed) { cls = 'badge-ok'; lbl = 'FIXED (SIM)'; }
    else if (isEnv) { cls = 'badge-crit'; lbl = 'EXPOSED .ENV'; }
    else if (f.size > 1024 * 1024) { cls = 'badge-warn'; lbl = 'OVERSIZED'; }
    return `<tr><td style="font-family:monospace">${escapeHtml(f.path)}</td><td>${formatBytes(f.size)}</td><td><span class="${cls}">${lbl}</span></td></tr>`;
  }).join('');
}

async function callBackend(endpoint, payload) {
  sfx.scan();
  $('statusMsg').textContent = 'Running Python metadata scan...';
  const res = await fetch(endpoint, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload)
  });
  const data = await res.json();
  if (!res.ok) {
    $('statusMsg').textContent = data.error || 'Scan failed';
    sfx.alert();
    return;
  }
  auditState = data;
  simulatedFixes.clear();
  $('statusMsg').textContent = `Audited ${data.files.length} files via Python`;
  if (data.findings.some((i) => i.sev === 'crit')) sfx.alert();
  else sfx.success();
  renderDashboard();
  $('fullAuditSection').scrollIntoView({ behavior: 'smooth' });
}

$('btnScanGh').addEventListener('click', () => callBackend('/api/scan-github', { repo: $('ghInput').value }));
$('btnLocalPath').addEventListener('click', () => {
  const folder = prompt('Enter full local folder path to scan (metadata-only):', '.');
  if (folder) callBackend('/api/scan-local', { path: folder });
});
$('navBroken').addEventListener('click', () => callBackend('/api/demo', { mode: 'broken' }));
$('navClean').addEventListener('click', () => callBackend('/api/demo', { mode: 'clean' }));
$('inlineSearch').addEventListener('input', renderDashboard);

function simulateAll() {
  auditState.findings.forEach((f) => simulatedFixes.add(f.id));
  sfx.success();
  renderDashboard();
}
function resetSim() {
  simulatedFixes.clear();
  renderDashboard();
}
$('sideSimAll').addEventListener('click', simulateAll);
$('extSimAll').addEventListener('click', simulateAll);
$('btnResetSim').addEventListener('click', resetSim);
$('extReset').addEventListener('click', resetSim);

function downloadFile(filename, content) {
  sfx.success();
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([content], { type: 'text/plain;charset=utf-8' }));
  a.download = filename;
  a.click();
}
$('sideGitignore').addEventListener('click', () => downloadFile('.gitignore', '.env\n.env.*\n__pycache__/\nnode_modules/\n*.log\n'));
$('extDlGitignore').addEventListener('click', () => downloadFile('.gitignore', '.env\n.env.*\n__pycache__/\nnode_modules/\n*.log\n'));
$('sideExportMd').addEventListener('click', () => downloadFile('health-report.md', `# Repo Health Report — ${auditState.repository}\nScore: ${$('kpiScore').textContent}\n\n` + auditState.findings.map((f) => `- [${f.sev.toUpperCase()}] ${f.title}: ${f.detail}`).join('\n')));
$('navExport').addEventListener('click', () => downloadFile('health-report.json', JSON.stringify(auditState, null, 2)));
$('extDlJson').addEventListener('click', () => downloadFile('health-report.json', JSON.stringify(auditState, null, 2)));

/* Load initial demo dataset from Python backend */
fetch('/api/demo', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ mode: 'broken' })
}).then((r) => r.json()).then((data) => {
  auditState = data;
  renderDashboard();
});
</script>
</body>
</html>
"""


# ==================== PYTHON HTTP SERVER HANDLER ====================

class RepoPulseHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return  # Keep console output clean

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        if self.path in ("/", "/index.html"):
            body = HTML_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_error(404, "Not Found")

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", 0))
        raw_body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
        try:
            payload = json.loads(raw_body)
        except json.JSONDecodeError:
            self._send_json(400, {"error": "Invalid JSON body"})
            return

        try:
            if self.path == "/api/scan-github":
                result = scan_github_repo(str(payload.get("repo", "")))
                self._send_json(200, result)
            elif self.path == "/api/scan-local":
                result = scan_local_directory(str(payload.get("path", ".")))
                self._send_json(200, result)
            elif self.path == "/api/demo":
                mode = payload.get("mode", "broken")
                if mode == "clean":
                    result = analyze_entries("demo/clean-repo", [
                        {"path": "README.md", "size": 2450},
                        {"path": ".gitignore", "size": 320},
                        {"path": "LICENSE", "size": 1080},
                        {"path": ".env.example", "size": 210},
                        {"path": "src/repocheck.py", "size": 5120},
                    ])
                else:
                    result = analyze_entries("demo/messy-repo", [
                        {"path": "src/app.py", "size": 4200},
                        {"path": "requirements.txt", "size": 180},
                        {"path": ".env", "size": 512},
                        {"path": "config/.env.production", "size": 640},
                        {"path": "assets/demo_recording.mp4", "size": int(14.6 * 1024 * 1024)},
                        {"path": "__pycache__/app.cpython-312.pyc", "size": 3400},
                    ])
                self._send_json(200, result)
            else:
                self._send_json(404, {"error": "Unknown API endpoint"})
        except urllib.error.HTTPError as exc:
            self._send_json(exc.code, {"error": f"GitHub API error ({exc.code})"})
        except Exception as exc:
            self._send_json(400, {"error": str(exc)})


def main() -> None:
    server = ThreadingHTTPServer((HOST, PORT), RepoPulseHandler)
    url = f"http://{HOST}:{PORT}"
    print(f"RepoPulse Python Server running at {url}")
    print("Press Ctrl+C to stop.")
    threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down RepoPulse server...")
        server.server_close()


if __name__ == "__main__":
    main()