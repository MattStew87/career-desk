"""Private local display for ordinary visible Chrome application retries."""
import asyncio
import contextlib
import os
from pathlib import Path
import secrets
import shutil
import tempfile


class ApplicationDisplay:
    def __init__(self, root):
        self.root = Path(root)
        self.process = None
        self.directory = None
        self.env = None

    async def start(self):
        if self.process and self.process.returncode is None:
            return self.env
        await self.close()
        self.directory = Path(tempfile.mkdtemp(prefix='display-', dir=self.root))
        authority = self.directory / 'Xauthority'
        authority.touch(mode=0o600)
        cookie = secrets.token_hex(16)

        async def authorize(display):
            proc = await asyncio.create_subprocess_exec('xauth', '-f', str(authority), 'add', display, '.', cookie,
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            if await proc.wait():
                raise RuntimeError('Could not authorize the private application display')

        try:
            await authorize(':0')
            self.process = await asyncio.create_subprocess_exec('Xvfb', '-displayfd', '1', '-screen', '0',
                '1440x1000x24', '-nolisten', 'tcp', '-auth', str(authority),
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            number = (await asyncio.wait_for(self.process.stdout.readline(), 10)).decode().strip()
            if not number.isdigit():
                raise RuntimeError('The private application display did not start')
            await authorize(':'+number)
            self.env = {**os.environ, 'DISPLAY': ':'+number, 'XAUTHORITY': str(authority)}
            return self.env
        except BaseException:
            await self.close()
            raise

    async def close(self):
        if self.process and self.process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                self.process.terminate()
            try:
                await asyncio.wait_for(self.process.wait(), 5)
            except asyncio.TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    self.process.kill()
                await self.process.wait()
        self.process = None
        self.env = None
        if self.directory:
            shutil.rmtree(self.directory, ignore_errors=True)
            self.directory = None
