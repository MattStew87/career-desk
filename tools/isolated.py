"""Run Career Desk checks with a fresh filesystem and loopback-only network."""
import argparse
from contextlib import contextmanager
import errno
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
WORK = Path('/desk')
PYTHON = '.venv/bin/python'
CODE = ('app', 'tests', 'tools', 'src', 'index.html', 'package.json', 'package-lock.json',
        'pytest.ini', 'tsconfig.json', 'vite.config.ts', 'server.py', 'manage.py',
        '.venv', 'node_modules')


def require_isolation():
    """Refuse direct execution of simulations, even with a copied environment."""
    parent = os.environ.get('CAREER_PARENT_NETWORK')
    if not parent or ROOT != WORK or os.readlink('/proc/self/ns/net') == parent:
        raise RuntimeError('Use .venv/bin/python -m tools.isolated for offline checks')
    if socket.if_nameindex() != [(1, 'lo')] or Path('/proc/net/route').read_text().splitlines()[1:]:
        raise RuntimeError('The replay network must contain only isolated loopback')
    if (WORK / 'data').exists() or (WORK / '.git').exists():
        raise RuntimeError('The replay workspace must be empty of production state')


@contextmanager
def isolated_chrome():
    """Use Playwright's default launch options inside the outer Linux sandbox."""
    from playwright.async_api import BrowserType

    require_isolation()
    def isolated_start(launch):
        async def start(browser_type, *args, **options):
            options.pop('chromium_sandbox', None)
            return await launch(browser_type, *args, **options)
        return start

    persistent = 'launch_persistent_context'
    with patch.object(BrowserType, 'launch', isolated_start(BrowserType.launch)), \
            patch.object(BrowserType, persistent, isolated_start(BrowserType.launch_persistent_context)):
        yield


def check_network(port):
    require_isolation()
    probes = [
        (socket.AF_INET, '127.0.0.1', port, {errno.ECONNREFUSED}),
        (socket.AF_INET, '192.0.2.1', 443, {errno.ENETUNREACH}),
        (socket.AF_INET6, '2001:db8::1', 443, {errno.ENETUNREACH, errno.EADDRNOTAVAIL}),
    ]
    for family, address, target, expected in probes:
        with socket.socket(family) as probe:
            probe.settimeout(1)
            if probe.connect_ex((address, target)) not in expected:
                raise RuntimeError('Network isolation probe failed')
    print('Isolation passed. No host loopback, external IPv4 or IPv6 access.', flush=True)


def launch(command, output, port):
    args = [
        'bwrap', '--unshare-all', '--new-session', '--die-with-parent', '--clearenv',
        '--ro-bind', '/usr', '/usr', '--symlink', 'usr/bin', '/bin', '--symlink', 'usr/lib', '/lib',
        '--symlink', 'usr/lib64', '/lib64', '--proc', '/proc', '--dev', '/dev',
        '--tmpfs', '/tmp', '--dir', '/tmp/user', '--dir', '/run', '--dir', '/desk',
        '--setenv', 'PATH', '/usr/bin:/bin', '--setenv', 'LANG', 'C.UTF-8',
        '--setenv', 'PYTHONDONTWRITEBYTECODE', '1',
        '--setenv', 'CAREER_PARENT_NETWORK', os.readlink('/proc/self/ns/net'),
        '--setenv', 'CAREER_CHECK_PORT', str(port),
    ]
    binaries = (Path.home() / '.cache/ms-playwright').glob('chromium-*/chrome-linux*/chrome')
    binary = max(binaries, key=lambda path: path.stat().st_mtime, default=None)
    if not binary:
        raise RuntimeError('Install the Playwright browser with .venv/bin/python -m playwright install chromium')
    print('Offline browser:', binary.parent.parent.name, flush=True)
    args.extend(['--ro-bind', str(binary.parent), '/opt/fixture-chromium',
                 '--symlink', '/opt/fixture-chromium/chrome', '/etc/alternatives/google-chrome'])
    for system_path in ('/etc/fonts', '/etc/libreoffice', '/etc/papersize',
                        '/etc/ld.so.cache', '/etc/localtime', '/etc/nsswitch.conf',
                        '/var/cache/fontconfig', '/etc/mime.types', '/sys/devices/system/cpu/online'):
        if Path(system_path).exists():
            args.extend(['--ro-bind', system_path, system_path])
    for name in CODE:
        args.extend(['--ro-bind', str((ROOT / name).resolve(strict=True)), str(WORK / name)])
    for name, text in (
        ('passwd', f'worker:x:{os.getuid()}:{os.getgid()}:worker:/tmp/user:/bin/sh\n'),
        ('group', f'worker:x:{os.getgid()}:\n'),
        ('hosts', '127.0.0.1 localhost\n::1 localhost\n'),
    ):
        (output / name).write_text(text)
        args.extend(['--ro-bind', str(output / name), '/etc/' + name])
    args.extend(['--bind', str(output), '/desk/.test-output', '--chdir', '/desk'])
    if (ROOT / 'node_modules/.vite-temp').is_dir():
        args.extend(['--tmpfs', '/desk/node_modules/.vite-temp'])
    args.extend(['--', PYTHON, '-m', 'tools.isolated', '_inside', *command])
    return subprocess.run(args, stdin=subprocess.DEVNULL, close_fds=True).returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('suite', choices=('check', 'pytest', 'ui', 'replay', 'history', '_inside'))
    parser.add_argument('args', nargs=argparse.REMAINDER)
    options = parser.parse_args()
    if options.suite == '_inside':
        require_isolation()
        check_network(int(os.environ['CAREER_CHECK_PORT']))
        if options.args:
            os.execvp(options.args[0], options.args)
        return 0
    commands = {
        'check': [],
        'pytest': [PYTHON, '-m', 'pytest', '-q', '-p', 'no:cacheprovider'],
        'ui': ['npm', 'run', 'verify:ui', '--'],
        'replay': [PYTHON, '-m', 'tools.replay'],
        'history': [PYTHON, '-m', 'tools.replay.history'],
    }
    if options.suite in ('check', 'history') and options.args:
        parser.error('This check takes no arguments')
    output_root = ROOT / '.test-output'
    output_root.mkdir(mode=0o700, exist_ok=True)
    if output_root.is_symlink():
        parser.error('Use a local output directory')
    output = Path(tempfile.mkdtemp(dir=output_root, prefix='isolated-'))
    if options.suite == 'history':
        source = output_root / 'history.jsonl'
        if source.is_symlink() or not source.is_file() or source.stat().st_size > 128*1024*1024:
            parser.error('Supply a sanitized local .test-output/history.jsonl up to 128 MiB')
        (output / 'history.jsonl').write_bytes(source.read_bytes())
    print('Evidence:', output, flush=True)
    with socket.socket() as sentinel:
        sentinel.bind(('127.0.0.1', 0))
        sentinel.listen(1)
        return launch(commands[options.suite] + options.args, output, sentinel.getsockname()[1])


if __name__ == '__main__':
    sys.exit(main())
