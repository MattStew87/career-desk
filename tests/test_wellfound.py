import base64

import pytest

from app import wellfound
from app.mail import body_text


GREENHOUSE = 'https://job-boards.greenhouse.io/example/jobs/12345'
POST_ID = '12345678-1234-1234-1234-123456789abc'


def test_sender_and_platform_links_have_separate_domain_rules():
    assert wellfound.sender('Wellfound Jobs <alerts@Mail.Wellfound.com>')
    assert wellfound.sender('jobs@wellfound.com')
    for value in ('jobs@angel.co', 'jobs@fakewellfound.com', 'jobs@wellfound.com.evil.org',
                  'jobs@wellfound.com <spam@example.org>', 'jobs@wellfound.com, spam@example.org'):
        assert not wellfound.sender(value)
    assert wellfound.host('https://links.wellfound.com/click')
    assert wellfound.host('https://angel.co/company/example')
    assert not wellfound.host('https://wellfound.com@example.org/')
    assert not wellfound.host('https://[broken')


@pytest.mark.parametrize('subject', [
    'Welcome to Wellfound', 'Verify your email to receive job alerts',
    'Your job alert was created', 'Job alert confirmation', 'Application received', 'New message about your job alert',
    'A recruiter wants to connect', 'Re: 3 new jobs for you',
])
def test_non_alerts_with_job_links_are_left_for_normal_classification(subject):
    assert wellfound.parse(subject, 'New jobs for you\nCompany: Example\n' + GREENHOUSE) is None


def test_html_digest_uses_mail_reader_text_and_keeps_exact_public_posting():
    url = GREENHOUSE + '?gh_src=abc123&utm_source=wellfound'
    html = f"""
        <p><a href="https://wellfound.com/company/blue-sky/jobs">Blue Sky</a></p>
        <p><a href="https://wellfound.com/jobs/42">Software Engineer at Blue Sky</a></p>
        <p><a href="{url}">Apply</a></p><p>{GREENHOUSE}</p>"""
    payload = {'mimeType': 'text/html', 'body': {'data': base64.urlsafe_b64encode(html.encode()).decode()}}
    assert wellfound.parse('3 new Software Engineer jobs', body_text(payload)) == wellfound.Alert(('Blue Sky',), (url,))


def test_plaintext_uses_explicit_employers_and_skips_noise():
    body = """Company: Test Labs
    Data Engineer at Acme AI • Remote
    Employer: ACME AI
    https://wellfound.com/company/red-fox/jobs?utm_source=mail
    Company: Unsubscribe
    Company: Software Engineer
    Contact us at support@example.com
    https://example.org/company/fake
    https://wellfound.com/jobs/12-engineer-at-unknown"""
    assert wellfound.parse('New jobs matching your preferences', body) == wellfound.Alert(('Test Labs', 'Acme AI', 'Red Fox'), ())


def test_an_alert_with_only_unsupported_links_is_still_an_alert():
    body = f"""https://links.wellfound.com/click?url={GREENHOUSE}
    https://wellfound.com/jobs/123
    https://wellfound.com/company/acme/jobs/123
    https://jobs.lever.co/acme/unsubscribe
    https://jobs.ashbyhq.com/acme/{POST_ID}/application
    https://jobs.lever.co/acme/{POST_ID}/apply
    https://jobs.lever.co.evil.org/acme/{POST_ID}
    https://[malformed
    {GREENHOUSE}?utm_source=mail&token=secret
    {GREENHOUSE}?redirect=https://example.org/
    {GREENHOUSE}/login"""
    assert wellfound.parse('Your daily job alert', body) == wellfound.Alert((), ())


def test_safe_postings_accepts_only_distinct_direct_urls_up_to_mail_limit():
    urls = [f'https://jobs.{host}/acme/{POST_ID}' for host in ('lever.co', 'eu.lever.co', 'ashbyhq.com')]
    urls.extend(f'https://boards.greenhouse.io/example/jobs/{i}' for i in range(1, 20))
    assert wellfound.safe_postings('\n'.join([urls[0], *urls])) == tuple(urls[:15])


def test_mail_cutoff_does_not_turn_an_action_url_into_a_posting():
    body = GREENHOUSE.rjust(60000) + '/login'
    assert wellfound.safe_postings(body) == ()
