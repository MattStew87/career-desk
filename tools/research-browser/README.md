# Research browser sign-in

This is a separate, human-controlled Chrome browser on Pine. It opens LinkedIn
and Indeed for the owner to sign in. A separate restricted controller supports job and people research. It has no
message, post, application, upload, or arbitrary click operation.

From the workspace root:

```bash
.venv/bin/python tools/research_browser.py start
.venv/bin/python tools/research_browser.py status
.venv/bin/python tools/research_browser.py link
.venv/bin/python tools/research_browser.py stop
```

The viewer listens on `127.0.0.1:8766`. Open the private link through Codex's
remote preview, or forward that port from Windows:

```powershell
ssh -N -o ExitOnForwardFailure=yes -L 8766:127.0.0.1:8766 user@your-host
```

Use the URL printed by `link`. Its fragment grants viewer access, so keep it
private. The fragment is exchanged for an HttpOnly cookie and removed from the
address bar. Closing the viewer or SSH connection leaves Chrome running.

Sign into both Chrome tabs. The toolbar's clipboard button can paste into the
focused remote field. Account verification is handled by the owner. Viewer
inputs are not logged or sent to a model.

## Storage and lifecycle

- `data/research-browser/profile/`: the dedicated persistent Chrome profile.
- `data/research-browser/viewer-token`: private viewer access token.
- `data/research-browser/vnc-password` and `Xauthority`: local display credentials.
- `data/research-browser/vendor/`: extracted Ubuntu x11vnc, libvncserver1,
  and noVNC packages; no system packages were installed.
- `data/research-browser/python/`: isolated `websockets==15.0.1` dependency.
- Component logs are local to that directory. There is no browser trace or
  ongoing screenshot recording.

The data directory is private (`0700`) and gitignored. Chrome uses its basic
password store on the headless host; filesystem permissions protect this profile,
not the Career Desk encrypted vault. Avoid saving account passwords in Chrome.
Cookies and browser state persist independently of the viewer and application
database. Copying this directory would copy account access.

Configure dedicated user services for persistent operation if needed.

VNC listens only on `127.0.0.1:5904` with authentication. Xvfb uses Xauthority
and has no TCP listener. The viewer requires its private cookie and validates
WebSocket origins. Chrome's sandbox remains enabled. Remote debugging is
disabled during human sign-in; no automation client can attach to this browser.
An old `profile/DevToolsActivePort` file from an earlier run may still exist,
but does not mean a debugging listener is active.

Use Settings → Networking → Open browser for manual sign-in. This takes exclusive
ownership and disconnects research. The global “I’m signed back in” action switches
to guarded research mode and checks both services; it never releases referral holds
or changes workload pauses. The authenticated dashboard proxies the viewer, so
its normal SSH tunnel is sufficient. The legacy private link still works for
human sign-in. Do not expose either service publicly.

Research uses Playwright with request allowlists, disabled service workers and
blocked sockets. Unexpected endpoints stop rather than weakening the policy.
LinkedIn and Indeed can still require human verification or restrict research.
Normal page views may be recorded by those services. Human sign-in uses native
Chrome without automation, preserving the Google sign-in flow.

Browser cookies stay in the private profile and are not copied into employer
application sessions. Arrange private backups for the database, documents and
browser profile according to your own retention policy.
