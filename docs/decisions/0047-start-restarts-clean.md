# 0047: `start` offers a clean restart

**Status:** accepted (2026-12-02)

## Context

`.\start.cmd` used to exit early whenever something answered `/health` on the saved port: "The
app is already running", then it opened the browser. That caused two problems:

- After a code change (a new branch, a pull), the old server kept running. Nothing said so.
- Another copy of Luna on the same port, such as a GitHub download in another folder, passed
  for this one. Running `start` in the dev folder opened the other copy's old app, and new
  features seemed missing.

The web app was also built only when `frontend/dist` was missing, so a changed frontend kept
its old build.

## Decision

1. **Already running.** For route C, the app counts as this folder's only if the process
   listening on the port runs from this folder's `backend`.
   - If it is this folder's, `start` compares the server's start time with the newest file in
     `backend/app`, `backend/migrations`, `requirements.txt`, `frontend/src`,
     `frontend/index.html`, `frontend/package.json` and the `.env` files.
   - If something changed, it lists what and asks "Restart it so it runs the latest
     version?" (default yes). Otherwise it asks "Restart it for a clean start?" (default no).
   - Restarting stops the app and goes through the normal start.
2. **Ollama.** Before a restart, `start` also offers to restart Ollama (default no). That frees
   the memory its loaded models hold. Route A's Ollama container restarts with the app anyway.
3. **Another copy on the port.** `start` names that copy's folder and PID and asks whether to
   stop it (default yes). It then stops the server and its python launcher. Any other program on
   the port is only named, and a free port is used, as before.
4. **The web app.** Where it was built here (`frontend/node_modules` exists), `start` asks
   whether to rebuild it when its source is newer than `frontend/dist/index.html`. It runs
   `npm ci` when `package-lock.json` changed. A downloaded `web-dist.zip` build is left alone.

`--yes` takes every default: restart after a change, keep running when nothing changed, and
stop another copy on the port.

## Not done

- `start.sh` (macOS and Linux) is unchanged.
- Docker routes have no change detection: they run the published image, not this folder's code.
