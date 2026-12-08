"""Runs ``mobile`` / ``mobile_file`` commands the way the chat tools do (subprocess, so App 自动化's
core binds to the test service's data dir). argv[1] = JSON list of steps:
["cmd", "<command>", "<stdin>"] or ["file", action, path, content]. Prints one JSON line per step."""
import json
import sys

from deeptutor.services.appauto.agent import runner

USER, SESSION = sys.argv[2] if len(sys.argv) > 2 else "alice", sys.argv[3] if len(sys.argv) > 3 else "chat-1"
for step in json.loads(sys.argv[1]):
    if step[0] == "cmd":
        ok, text = runner.run_command(USER, USER.title(), SESSION, step[1], step[2] if len(step) > 2 else "")
    else:
        ok, text = runner.file_op(USER, SESSION, step[1], step[2] if len(step) > 2 else "", step[3] if len(step) > 3 else "")
    print(json.dumps({"ok": ok, "text": text}, ensure_ascii=False), flush=True)
