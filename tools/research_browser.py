"""Human sign-in browser, isolated from Career Desk's application worker.

Run with the project Python. The viewer is loopback-only and requires the
private link produced by `link`. It never runs a model or submits bot work.
"""
import argparse
import asyncio
import contextlib
import hmac
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import sys
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / 'data/research-browser'
VENDOR = DATA / 'vendor'
PORT = 8766
VNC_PORT = 5904
UNIT = 'career-research-browser.service'
COOKIE = 'career_research_view'
sys.path.insert(0, str(DATA / 'python'))
sys.path.insert(0, str(ROOT))


def private_value(name, size):
    path = DATA / name
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return path.read_text().strip()
    value = secrets.token_hex(size)
    with os.fdopen(fd, 'w') as out:
        out.write(value + '\n')
    return value


def valid_origin(origin, host):
    parsed = urlsplit(origin or '')
    return parsed.scheme in ('http', 'https') and parsed.netloc == host


def create_app():
    from fastapi import FastAPI, HTTPException, Request, WebSocket
    from fastapi.responses import FileResponse, JSONResponse
    from fastapi.staticfiles import StaticFiles

    DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
    token = private_value('viewer-token', 32)
    password = private_value('vnc-password', 4)
    from app.research_access import GuardedBrowser
    controller_token = private_value('controller-token', 32)
    mode = {'name': 'manual', 'chrome': None, 'guard': None, 'env': None}
    mode_lock = asyncio.Lock()
    children = []
    logs = []

    def launch(name, argv, env):
        log = open(DATA / (name + '.log'), 'ab', buffering=0)
        logs.append(log)
        child = subprocess.Popen(argv, env=env, stdout=log, stderr=log,
                                 stdin=subprocess.DEVNULL)
        children.append(child)
        return child

    async def wait_port(port, process):
        for _ in range(100):
            if process.poll() is not None:
                raise RuntimeError('Browser component exited; inspect its local log')
            try:
                reader, writer = await asyncio.open_connection('127.0.0.1', port)
                writer.close()
                await writer.wait_closed()
                return
            except OSError:
                await asyncio.sleep(.1)
        raise RuntimeError('Browser component did not become ready')

    async def watch():
        while True:
            await asyncio.sleep(3)
            guard_failed = mode['guard'] and mode['guard'].context and not mode['guard'].context.browser.is_connected()
            if guard_failed or any(p.poll() is not None for p in children):
                os.kill(os.getpid(), signal.SIGTERM)
                return

    @contextlib.asynccontextmanager
    async def lifespan(app):
        watcher = None
        try:
            for port in (VNC_PORT,):
                with socket.socket() as probe:
                    probe.bind(('127.0.0.1', port))
            display = next(n for n in range(97, 117)
                           if not Path(f'/tmp/.X11-unix/X{n}').exists()
                           and not Path(f'/tmp/.X{n}-lock').exists())
            authority = DATA / 'Xauthority'
            subprocess.run(['xauth', '-f', str(authority), 'add', f':{display}',
                            '.', secrets.token_hex(16)], check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            authority.chmod(0o600)
            env = {**os.environ, 'DISPLAY': f':{display}', 'XAUTHORITY': str(authority),
                   'LD_LIBRARY_PATH': str(VENDOR / 'usr/lib/x86_64-linux-gnu')}
            xvfb = launch('display', ['Xvfb', f':{display}', '-screen', '0',
                          '1440x1000x24', '-nolisten', 'tcp', '-auth', str(authority)], env)
            for _ in range(50):
                if Path(f'/tmp/.X11-unix/X{display}').exists():
                    break
                if xvfb.poll() is not None:
                    raise RuntimeError('Virtual display did not start')
                await asyncio.sleep(.1)
            profile = DATA / 'profile'
            profile.mkdir(mode=0o700, exist_ok=True)
            # Account sign-in is human-controlled; do not enable DevTools or
            # attach an automation client while the owner authenticates.
            chrome = launch('chrome', ['/usr/bin/google-chrome',
                '--user-data-dir=' + str(profile), '--no-first-run',
                '--no-default-browser-check', '--disable-sync',
                '--disable-background-networking', '--disable-default-apps',
                '--disable-dev-shm-usage', '--disable-gpu', '--password-store=basic',
                '--disable-session-crashed-bubble', '--window-position=0,0',
                '--window-size=1440,1000',
                'https://www.linkedin.com/login', 'https://secure.indeed.com/auth'], env)
            mode.update(chrome=chrome, env=env)
            vnc = launch('vnc', [str(VENDOR / 'usr/bin/x11vnc'), '-norc',
                '-display', f':{display}', '-auth', str(authority),
                '-listen', '127.0.0.1', '-localhost', '-no6', '-rfbport', str(VNC_PORT),
                '-passwdfile', str(DATA / 'vnc-password'), '-forever', '-shared',
                '-noxdamage', '-quiet'], env)
            await wait_port(VNC_PORT, vnc)
            if chrome.poll() is not None:
                raise RuntimeError('Chrome did not start')
            if (DATA / 'mode').exists() and (DATA / 'mode').read_text().strip() == 'research':
                await change_mode('research')
            watcher = asyncio.create_task(watch())
            yield
        finally:
            if watcher:
                watcher.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await watcher
            if mode['guard']:
                await mode['guard'].close()
            # Chrome exits before the display, flushing its persistent profile.
            for process in reversed(children):
                if process.poll() is None:
                    process.terminate()
                    try:
                        await asyncio.to_thread(process.wait, timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        await asyncio.to_thread(process.wait)
            for log in logs:
                log.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    def authorized(cookies):
        return hmac.compare_digest(cookies.get(COOKIE, ''), token)

    @app.middleware('http')
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers['Cache-Control'] = 'no-store'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; connect-src 'self'; frame-ancestors 'none'"
        return response

    async def change_mode(target):
        if mode['name'] == target:
            (DATA / 'mode').write_text(target)
            return
        if mode['guard']:
            await mode['guard'].close()
            mode['guard'] = None
        if mode['chrome']:
            child = mode['chrome']
            if child in children: children.remove(child)
            child.terminate()
            await asyncio.to_thread(child.wait, timeout=20)
            mode['chrome'] = None
        mode['name'] = 'unavailable'
        if target == 'research':
            guard = GuardedBrowser(DATA / 'profile', mode['env'])
            try: await guard.start()
            except BaseException:
                await guard.close()
                raise
            mode['guard'] = guard
        else:
            mode['chrome'] = launch('chrome', ['/usr/bin/google-chrome',
                '--user-data-dir=' + str(DATA / 'profile'), '--no-first-run',
                '--no-default-browser-check', '--disable-sync', '--disable-background-networking',
                '--disable-default-apps', '--disable-dev-shm-usage', '--disable-gpu',
                '--password-store=basic', '--disable-session-crashed-bubble',
                '--window-size=1440,1000', 'https://www.linkedin.com/login',
                'https://secure.indeed.com/auth'], mode['env'])
        mode['name'] = target
        (DATA / 'mode').write_text(target)
        (DATA / 'mode').chmod(0o600)

    @app.post('/control/{action}')
    async def control(action: str, request: Request):
        if not hmac.compare_digest(request.headers.get('authorization', ''), 'Bearer ' + controller_token):
            raise HTTPException(403)
        async with mode_lock:
            body = await request.json()
            try:
                if action == 'manual':
                    await change_mode('manual')
                    return {'mode': mode['name']}
                if action == 'check':
                    if mode['name'] != 'research' and not body.get('resume'):
                        return {'mode': mode['name'], 'connections': []}
                    await change_mode('research')
                    result = [await mode['guard'].verified_check(site) for site in ('linkedin', 'indeed')]
                    return {'mode': mode['name'], 'connections': result}
                if action == 'application_state' and mode['guard']:
                    from app.quick_apply import application_scope, scoped_state
                    scope=application_scope(str(body.get('url','')))
                    if not scope: raise ValueError('A specific job-board posting is required')
                    check=await mode['guard'].check(scope.site)
                    if check['state']!='connected':raise ValueError(check['reason'] or 'The account could not be verified')
                    async with mode['guard'].lock:
                        return scoped_state(await mode['guard'].context.storage_state(),scope.site)
                if action == 'read' and mode['guard']:
                    return await mode['guard'].read(str(body.get('url', '')))
                if action == 'status': return {'mode': mode['name']}
                raise HTTPException(400)
            except HTTPException: raise
            except Exception as e:
                return {'error': str(e)[:300]}

    @app.get('/')
    async def home():
        return FileResponse(ROOT / 'tools/research-browser/index.html')

    @app.get('/health')
    async def health():
        return {'ok': all(p.poll() is None for p in children)}

    @app.post('/unlock')
    async def unlock(request: Request):
        if not valid_origin(request.headers.get('origin'), request.headers.get('host')):
            raise HTTPException(403)
        if int(request.headers.get('content-length', '0')) > 1024:
            raise HTTPException(413)
        body = await request.json()
        supplied = body.get('token', '') if isinstance(body, dict) else ''
        if not isinstance(supplied, str) or not hmac.compare_digest(supplied, token):
            raise HTTPException(403)
        response = JSONResponse({'ok': True})
        response.set_cookie(COOKIE, token, httponly=True, samesite='strict', max_age=86400)
        return response

    @app.get('/connection')
    async def connection(request: Request):
        if not authorized(request.cookies):
            raise HTTPException(401)
        return {'password': password}

    @app.websocket('/screen')
    async def screen(ws: WebSocket):
        if not authorized(ws.cookies) or not valid_origin(ws.headers.get('origin'), ws.headers.get('host')):
            await ws.close(code=1008)
            return
        await ws.accept(subprotocol='binary' if 'binary' in ws.scope.get('subprotocols', []) else None)
        reader, writer = await asyncio.open_connection('127.0.0.1', VNC_PORT)

        async def to_browser():
            while chunk := await reader.read(65536):
                await ws.send_bytes(chunk)

        async def to_desktop():
            while True:
                data = await ws.receive_bytes()
                if mode['name'] != 'manual':
                    await ws.close(code=1008)
                    return
                writer.write(data)
                await writer.drain()

        tasks = [asyncio.create_task(to_browser()), asyncio.create_task(to_desktop())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            writer.close()
            await writer.wait_closed()
            with contextlib.suppress(Exception):
                await ws.close()

    app.mount('/viewer', StaticFiles(directory=ROOT / 'tools/research-browser'), name='viewer')
    app.mount('/novnc', StaticFiles(directory=VENDOR / 'usr/share/novnc'), name='novnc')
    return app


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['serve', 'start', 'stop', 'status', 'link'])
    args = parser.parse_args()
    os.umask(0o077)
    if args.action == 'serve':
        import uvicorn
        uvicorn.run(create_app(), host='127.0.0.1', port=PORT, access_log=False,
                    ws='websockets', ws_max_size=1024 * 1024)
    elif args.action == 'link':
        print(f'http://localhost:{PORT}/#' + (DATA / 'viewer-token').read_text().strip())
    elif args.action == 'start':
        if subprocess.run(['systemctl', '--user', 'is-active', '--quiet', UNIT]).returncode == 0:
            print('Research browser is already running.')
            return
        subprocess.run(['systemd-run', '--user', '--unit=' + UNIT, '--collect',
            '--property=Description=Career Desk human research sign-in browser',
            '--property=WorkingDirectory=' + str(ROOT), '--property=Restart=on-failure',
            '--property=RestartSec=5', '--property=UMask=0077', '--property=KillMode=mixed',
            '--property=TimeoutStopSec=40', str(ROOT / '.venv/bin/python'),
            str(Path(__file__).resolve()), 'serve'], check=True)
    else:
        subprocess.run(['systemctl', '--user', args.action, UNIT, '--no-pager'], check=True)


if __name__ == '__main__':
    main()
