from html import escape

from app.net import description_html, plain
from test_core import client


def test_encoded_board_description_keeps_structure_without_active_content(client):
    raw='<h2>What you will do</h2><p>Build <strong>database systems</strong>.</p><ul><li>Operate PostgreSQL</li><li>Plan capacity</li></ul><script>alert(1)</script><img src="https://example.com/tracker"><a href="javascript:alert(1)" onclick="alert(1)">Unsafe link</a><a href="https://example.com/job">Posting</a>'
    encoded=escape(escape(raw))
    jid=client.post('/api/jobs',json={'title':'Engineer','company':'Example','description':encoded}).json()['id']
    rendered=client.get('/api/jobs/'+jid).json()['description_html']
    assert '<h3>What you will do</h3>' in rendered
    assert '<strong>database systems</strong>' in rendered
    assert '<ul><li>Operate PostgreSQL</li><li>Plan capacity</li></ul>' in rendered
    for unsafe in ('<script','<img','javascript:','onclick=','alert(1)'): assert unsafe not in rendered
    assert 'rel="noopener noreferrer"' in rendered
    text=plain(encoded)
    assert '<p>' not in text and '\n• Operate PostgreSQL\n' in text
    assert 'Build database systems.' in text


def test_plain_description_preserves_paragraphs_and_literal_text():
    rendered=description_html('Salary < 150k & benefits\nRemote\n\nResponsibilities\n• Build services')
    assert rendered=='<p>Salary &lt; 150k &amp; benefits<br>Remote</p><p>Responsibilities<br>• Build services</p>'
