"""Private, append-only application evidence, independent of reporting a submission."""
import io
import tempfile
from pathlib import Path

from PIL import Image, ImageOps

from ..answer_search.manual import eligible
from ..store import dump, now, uid

MAX_BYTES=10*1024*1024


def latest(c,jid):
    row=c.execute("""SELECT json_extract(details,'$.path') path,created_at at FROM event
        WHERE job_id=? AND kind='manual_screenshot' ORDER BY created_at DESC,rowid DESC LIMIT 1""",(jid,)).fetchone()
    return dict(row) if row else None


def check_stage(c,jid,stage):
    from ..workflow import GROUP_SQL
    job=c.execute(f"""SELECT {GROUP_SQL} stage FROM job j WHERE j.id=? AND archived=0
        AND submission_state='none' AND NOT EXISTS(SELECT 1 FROM run WHERE job_id=j.id
        AND kind='apply' AND state='running')""",(jid,)).fetchone()
    if not job or job['stage']!=stage:
        raise ValueError('This issue changed or an application is running. Refresh before continuing.')


def check_current(c,jid,expected):
    if (latest(c,jid) or {}).get('path','')!=expected:
        raise ValueError('The screenshot changed. Reopen this application to review it.')


def normalize(data):
    if len(data)>MAX_BYTES:
        raise ValueError('Use an image up to 10 MB.')
    try:
        with Image.open(io.BytesIO(data),formats=('PNG','JPEG','WEBP')) as image:
            if image.width*image.height>25_000_000 or getattr(image,'is_animated',False):
                raise ValueError('Use one still screenshot up to 25 megapixels.')
            image=ImageOps.exif_transpose(image).convert('RGBA')
            image.info.clear()
            return image
    except (Image.DecompressionBombError,OSError,SyntaxError,EOFError) as exc:
        raise ValueError('Choose a readable PNG, JPEG or WebP screenshot.') from exc


def save(store,jid,data,previous):
    with normalize(data) as image, tempfile.NamedTemporaryFile(
        dir=store.root/'evidence',suffix='.png',delete=False
    ) as output:
        path=Path(output.name)
        try:
            image.save(output,format='PNG',compress_level=2)
            output.flush()
            with store.connect(True) as c:
                eligible(c,jid)
                check_current(c,jid,previous)
                c.execute('INSERT INTO event VALUES(?,?,?,?,?,?)',
                          (uid(),jid,'manual_screenshot','Manual screenshot saved',
                           dump({'path':'evidence/'+path.name}),now()))
        except BaseException:
            path.unlink(missing_ok=True)
            raise
    return {'ok':True}
