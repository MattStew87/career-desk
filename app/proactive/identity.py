"""Identity keys shared by the two networking workflows."""
from urllib.parse import urlsplit

from ..networking import profile_url


def profile(raw):
    url = profile_url(raw)
    parts = urlsplit(url)
    if not parts.hostname or parts.port not in (None, 80, 443):
        raise ValueError('Use a professional profile link.')
    if parts.hostname == 'www.linkedin.com':
        slug = parts.path.split('/')[2]
        if not slug or len(parts.path.split('/')) != 3:
            raise ValueError('Choose an individual LinkedIn profile.')
        return 'https://www.linkedin.com/in/' + slug.lower()
    return url


def linked(db, url):
    found = db.execute("""SELECT id FROM person WHERE url=?
                          UNION ALL SELECT person_id FROM network_profile WHERE url=? LIMIT 1""",
                       (url, url)).fetchone()
    if not found and url.startswith('https://www.linkedin.com/in/'):
        found = db.execute('SELECT id FROM person WHERE lower(url)=lower(?)', (url,)).fetchone()
    return found[0] if found else None


def duplicate(db, candidate):
    if linked(db, candidate['url']):
        return True
    if db.execute('SELECT 1 FROM person WHERE lower(name)=lower(?) AND lower(company)=lower(?) LIMIT 1',
                  (candidate['name'], candidate['company'])).fetchone():
        return True
    email = (candidate.get('email_contact') or {}).get('address')
    return bool(email and db.execute("""SELECT 1 FROM contact_email WHERE state='found'
                                     AND lower(address)=lower(?) LIMIT 1""",(email,)).fetchone())
