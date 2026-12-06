"""Start Brush or LichtFeld Studio on the finished project.

- both read images/, masks/ (black = ignore) and sparse/0/
- command lines are templates the user can edit, as both programs change their flags
- the trainer runs on its own; its output goes to <project>/<trainer>.log
"""
from __future__ import annotations

import shlex
import subprocess
from pathlib import Path

from .tools import IS_WIN, load_settings, tool_path

DEFAULT_TEMPLATES = {
    # --export-every {half}: Brush saves a .ply halfway and at the end
    # {eval}: with Measure quality on, every 8th image is held back and rendered at the end
    "brush": "{exe} {data} --with-viewer --total-steps {steps} --export-every {half} --export-path {out} {maxres} {eval}",
    "lichtfeld": "{exe} -d {data} -o {out} -i {steps} --mask-mode ignore --train",
}


def templates():
    """- default command templates, overridden by the user's"""
    t = dict(DEFAULT_TEMPLATES)
    t.update(load_settings().get("templates", {}))
    return t


def build_command(trainer: str, project: Path, steps: int, max_res: int = 0, measure: bool = False):
    """- fill a template: {exe} {data} {out} {steps} {half} {maxres} {eval}"""
    exe = tool_path(trainer)
    out = project / "splat"
    out.mkdir(exist_ok=True)
    tpl = templates()[trainer]
    parts = shlex.split(tpl, posix=not IS_WIN)
    maxres = []
    if max_res:
        maxres = ["--max-resolution", str(int(max_res))] if trainer == "brush" else []
    evalargs = []
    if measure and trainer == "brush":
        from .quality import EVAL_EVERY
        evalargs = ["--eval-split-every", str(EVAL_EVERY), "--eval-every", str(int(steps)), "--eval-save-to-disk"]
    repl = {"{exe}": exe, "{data}": str(project), "{out}": str(out), "{steps}": str(int(steps)),
            "{half}": str(max(1, int(steps) // 2))}
    cmd = []
    for p in parts:
        if p == "{maxres}":
            cmd += maxres
            continue
        if p == "{eval}":
            cmd += evalargs
            evalargs = []
            continue
        for k, v in repl.items():
            p = p.replace(k, v)
        p = p.strip('"')
        if p:
            cmd.append(p)
    return cmd + evalargs   # a template of the user's without {eval}: added at the end


def launch(trainer: str, project: Path, steps: int, log, max_res: int = 0, measure: bool = False):
    """- start the trainer detached from this server"""
    cmd = build_command(trainer, project, steps, max_res, measure)
    log("$ " + " ".join(cmd))
    logf = open(project / f"{trainer}.log", "w")
    kw = {}
    if IS_WIN:
        kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    try:
        proc = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT, cwd=str(project), **kw)
    finally:
        logf.close()
    return proc
