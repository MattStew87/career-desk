"""Saved facts and standing permissions must still be usable when a control is acted on."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app import answers, knowledge
from app.answer_search import groups, manual
from app.browser import BrowserRunner
from app.mail import Gmail
from app.profile import Profile
from test_application import application_site
from test_core import store


def job(store):
    return store.upsert_job(dict(company='Crow Labs', title='Engineer', status='needs_you'))[0]


async def proposals(store, question, options=('Yes', 'No')):
    action = AsyncMock(return_value='continue')
    runner = SimpleNamespace(store=store, sessions={}, action=action)
    control = dict(id='0:c1', tag='select', type='select-one', label=question,
                   value='', disabled=False, options=[dict(label=o) for o in options])
    await BrowserRunner.fill_known(runner, job(store), {'controls': [control]}, Profile())
    return [call.args[1]['value'] for call in action.await_args_list]


@pytest.mark.asyncio
@pytest.mark.parametrize('question', [
    'Will you enter into a binding arbitration agreement?',
    'I authorize a background check.',
    'I consent to recording my interview.',
    'I acknowledge the AI-generated application notice and waive my rights.',
])
async def test_prior_yes_cannot_authorize_a_new_commitment(store, question):
    answers.save_clean(store, knowledge.AI_NOTICE_PERMISSION, 'Yes')
    answers.save_clean(store, question, 'Yes')
    assert not await proposals(store, question)
    assert not groups.identity({'question': question})
    assert not knowledge.search(store, question)['evidence']
    result = await manual.handle(store, None, store.job(job(store)), 'preview-answer', {'question': question})
    assert not result['answer']


@pytest.mark.asyncio
async def test_conflicting_facts_block_reuse_until_resolved(store):
    question = 'Can you work every Saturday?'
    aid = answers.save_clean(store, question, 'Yes')
    conflict = answers.save_clean(store, 'CAN YOU WORK EVERY SATURDAY *', 'No')
    assert not await proposals(store, question)
    assert not knowledge.search(store, question)['evidence']
    store.execute("UPDATE answer_review SET state='superseded' WHERE answer_id=?", (conflict,))
    assert await proposals(store, question) == ['Yes']
    assert knowledge.search(store, question)['evidence'][0]['source'] == f'answer:{aid}:0'


@pytest.mark.asyncio
async def test_standing_instructions_stop_at_revocation(store):
    permissions = {
        knowledge.SOURCE_DEFAULT: 'Crow Board', knowledge.PRIVACY_PERMISSION: 'Accept',
        knowledge.AI_NOTICE_PERMISSION: 'Yes', knowledge.SUBJECTIVE_PERMISSION: 'Yes',
        knowledge.OPTIONAL_CONTACT: 'No',
    }
    for q, a in permissions.items():
        answers.save_clean(store, q, a)
    question = 'Where did you find this position?'
    options = ('Crow Board', 'Elsewhere')
    assert await proposals(store, question, options) == ['Crow Board']
    store.execute("UPDATE answer_review SET state='superseded'")
    assert not await proposals(store, question, options)
    runner = BrowserRunner(store, None, Gmail(store), allow_local=True)
    context = runner.candidate_context(store.job(job(store)), Profile(), {'controls': []})
    assert not any(context['standing_permissions'].values())


@pytest.mark.asyncio
async def test_archived_sources_cannot_reenter_as_saved_or_recorded_answers(store):
    question = 'Have you administered pollen databases?'
    aid = answers.save_clean(store, question, 'Yes', sources=['resume:archived:0'])
    source = 'answer:' + aid
    answers.save_clean(store, 'Citizen declaration', 'I am a citizen of the United States.', sources=[source])
    prior = {question: {'value': 'Yes', 'sources': [source]}}
    assert not knowledge.search(store, question, application_answers=prior)['evidence']
    assert not await proposals(store, question)
    assert not await proposals(store, 'Are you a US citizen?')
    store.set('question_resolution:example', {'question': question, 'answer': 'Yes', 'sources': [source]})
    assert knowledge.question_resolution(store, 'example') is None


@pytest.mark.asyncio
async def test_action_checks_observed_control_and_current_source_before_changing_form(store, application_site):
    url, handler = application_site
    jid, _ = store.upsert_job(dict(company='Crow Labs', title='Engineer', url=url))
    browser = BrowserRunner(store, None, Gmail(store), allow_local=True)
    question = 'Can you work every Saturday?'
    aid = answers.save_clean(store, question, 'Yes')
    try:
        page = (await browser.session(jid))['page']
        await page.set_content(f"""
            <fieldset><legend>I authorize a background investigation.</legend>
            <label>Yes<input type="radio" name="choice"></label></fieldset>
            <label>{question}<select><option value="">Choose</option><option>Yes</option></select></label>
            <button type="button">I accept the arbitration agreement</button>""")
        radio, dropdown, button = (await browser.observe(jid))['controls']
        action = dict(question=question, fact_sources=['answer:' + aid])
        for control, kind in [(radio, 'check'), (button, 'click')]:
            with pytest.raises(ValueError):
                await browser.action(jid, dict(action, action=kind, target=control['id'], value='true'))
        store.execute("UPDATE answer_review SET state='superseded' WHERE answer_id=?", (aid,))
        with pytest.raises(ValueError):
            await browser.action(jid, dict(action, action='select', target=dropdown['id'], value='Yes'))
        assert not await page.locator('input').is_checked()
        assert not await page.locator('select').input_value()
        assert not store.job(jid)['answers'] and not handler.submissions
    finally:
        await browser.close()


@pytest.mark.asyncio
async def test_standing_notices_do_not_authorize_unrelated_terms(store):
    answers.save_clean(store, knowledge.PRIVACY_PERMISSION, 'Yes')
    answers.save_clean(store, knowledge.AI_NOTICE_PERMISSION, 'Yes')
    question = 'I authorize the use of artificial intelligence to score my application.'
    answers.save_clean(store, question, 'Yes')
    assert not await proposals(store, question)


@pytest.mark.asyncio
async def test_updated_answer_cannot_be_replayed_from_an_older_resolution(store):
    question = 'Can you work every Saturday?'
    aid = answers.save_clean(store, question, 'Yes')
    sources = ['answer:' + aid]
    store.set('question_resolution:example', dict(question=question, answer='Yes', sources=sources))
    assert knowledge.question_resolution(store, 'example')['answer'] == 'Yes'
    answers.save_clean(store, question, 'No')
    assert not knowledge.question_resolution(store, 'example')
    assert await proposals(store, question) == ['No']


@pytest.mark.asyncio
async def test_unobserved_change_and_coordinate_click_cannot_accept_terms(store, application_site):
    url, _ = application_site
    jid, _ = store.upsert_job(dict(company='Crow Labs', title='Engineer', url=url))
    browser = BrowserRunner(store, None, Gmail(store), allow_local=True)
    try:
        page = (await browser.session(jid))['page']
        await page.set_content('<label for="opt">Can you work weekends?</label><input type="checkbox" id="opt">')
        control = (await browser.observe(jid))['controls'][0]
        await page.locator('label').evaluate("e => e.textContent='I accept the arbitration agreement'")
        with pytest.raises(ValueError):
            await browser.action(jid, dict(action='check', target=control['id'], value='true'))
        await browser.observe(jid)
        box = await page.locator('label').bounding_box()
        with pytest.raises(ValueError):
            await browser.action(jid, dict(action='click_xy', x=box['x']+2, y=box['y']+2))
        assert not await page.locator('input').is_checked()
    finally:
        await browser.close()


@pytest.mark.asyncio
async def test_approval_changes_in_flight_are_checked_before_queueing(store):
    jid = job(store)
    question = 'Can you work every Saturday?'
    aid = answers.save_clean(store, question, 'Yes')
    store.task('browser', 'Missing fact', '', jid, details={'question': question})

    async def decide(*args):
        store.execute("UPDATE answer_review SET state='superseded' WHERE answer_id=?", (aid,))
        return {'answerable': True, 'answer': 'Yes', 'sources': [f'answer:{aid}:0']}

    assert await knowledge.revisit_waiting(store, SimpleNamespace(decide=decide)) == 0
    assert not store.get('question_resolution:' + jid) and not store.rows('SELECT * FROM run')


@pytest.mark.asyncio
async def test_revised_answer_id_cannot_authorize_the_earlier_choice(store, application_site):
    url, _ = application_site
    jid, _ = store.upsert_job(dict(company='Crow Labs', title='Engineer', url=url))
    browser = BrowserRunner(store, None, Gmail(store), allow_local=True)
    question = 'Can you work every Saturday?'
    aid = answers.save_clean(store, question, 'Yes')
    try:
        page = (await browser.session(jid))['page']
        await page.set_content(f'<label>{question}<select><option value="">Choose</option><option>Yes</option><option>No</option></select></label>')
        control = (await browser.observe(jid))['controls'][0]
        answers.save_clean(store, question, 'No')
        with pytest.raises(ValueError):
            await browser.action(jid, dict(action='select', target=control['id'], value='Yes', fact_sources=['answer:' + aid]))
        assert not await page.locator('select').input_value()
        assert await browser.fill_known(jid, await browser.observe(jid), Profile())
        assert await page.locator('select').input_value() == 'No'
    finally:
        await browser.close()


@pytest.mark.asyncio
async def test_revised_choice_cannot_return_through_application_history(store):
    jid = job(store)
    question = 'Which weekday can you visit?'
    aid = answers.save_clean(store, question, 'Friday')
    source = f'answer:{aid}:0'
    prior = {question: dict(value='Friday', sources=[source])}
    store.update_job(jid, answers=prior)
    store.set('question_resolution:' + jid, dict(question=question, answer='Friday', sources=[source]))
    answers.save_clean(store, question, 'Thursday')
    preview = await manual.handle(store, None, store.job(jid), 'preview-answer', {'question': question})
    assert not preview['answer'] and preview['previous'] == 'Friday'
    assert not knowledge.question_resolution(store, jid)
    evidence = knowledge.search(store, question, application_answers=prior)['evidence']
    assert any('Thursday' in row['text'] for row in evidence)
    assert all('Friday' not in row['text'] for row in evidence)
    assert store.job(jid)['answers'] == prior


@pytest.mark.asyncio
async def test_edited_free_text_and_unrelated_privacy_terms_do_not_reach_form(store, application_site):
    url, _ = application_site
    jid, _ = store.upsert_job(dict(company='Crow Labs', title='Engineer', url=url))
    runner = BrowserRunner(store, None, Gmail(store), allow_local=True)
    aid = answers.save_clean(store, 'Preferred weekday?', 'Tuesday')
    permission = answers.save_clean(store, knowledge.PRIVACY_PERMISSION, 'Accept')
    try:
        page = (await runner.session(jid))['page']
        await page.set_content("""
            <label>Which day do you prefer?<input></label>
            <label>I accept the privacy policy and permit sharing with partners<input type="checkbox" required></label>
            <label>I acknowledge the privacy notice<input type="checkbox" required></label>""")
        day, sharing, notice = (await runner.observe(jid))['controls']
        answers.save_clean(store, 'Preferred weekday?', 'Wednesday')
        with pytest.raises(ValueError):
            await runner.action(jid, dict(action='fill', target=day['id'], value='Tuesday', fact_sources=[f'answer:{aid}:0']))
        action = dict(action='check', value='true', fact_sources=['answer:' + permission])
        with pytest.raises(ValueError):
            await runner.action(jid, dict(action, target=sharing['id']))
        await runner.action(jid, dict(action, target=notice['id']))
        assert not await page.locator('input').first.input_value()
        assert not await page.locator('input').nth(1).is_checked()
        assert await page.locator('input').last.is_checked()
    finally:
        await runner.close()


@pytest.mark.asyncio
async def test_privacy_group_cannot_expand_the_scope_of_a_checkbox(store, application_site):
    url, _ = application_site
    jid, _ = store.upsert_job(dict(company='Crow Labs', title='Engineer', url=url))
    runner = BrowserRunner(store, None, Gmail(store), allow_local=True)
    answers.save_clean(store, knowledge.PRIVACY_PERMISSION, 'Accept')
    try:
        page = (await runner.session(jid))['page']
        await page.set_content("""
            <fieldset><legend>Recruiting privacy notice</legend>
            <label>Share my personal data with our subsidiaries<input type="checkbox" required></label>
            </fieldset>""")
        checkbox = (await runner.observe(jid))['controls'][0]
        with pytest.raises(ValueError):
            await runner.action(jid, dict(action='check', target=checkbox['id'], value='true'))
        assert not await page.locator('input').is_checked()
    finally:
        await runner.close()


@pytest.mark.asyncio
async def test_changed_choice_needs_current_evidence_even_after_reformatting(store, application_site):
    url, _ = application_site
    jid, _ = store.upsert_job(dict(company='Crow Labs', title='Engineer', url=url))
    runner = BrowserRunner(store, None, Gmail(store), allow_local=True)
    question = 'What is your preferred reporting office?'
    answers.save_clean(store, question, 'North')
    answers.save_clean(store, question, 'South')
    prior = knowledge.search(store, question)['evidence'][0]['source']
    try:
        page = (await runner.session(jid))['page']
        await page.set_content(f'<label>{question}<select><option value="">Choose</option><option>South Office</option><option>West Office</option></select></label>')
        target = (await runner.observe(jid))['controls'][0]['id']
        answers.save_clean(store, question, 'West')
        with pytest.raises(ValueError):
            await runner.action(jid, dict(action='select', target=target, value='South Office', fact_sources=[prior]))
        assert not await page.locator('select').input_value()
        current = knowledge.search(store, question)['evidence'][0]['source']
        assert current != prior
        await runner.action(jid, dict(action='select', target=target, value='West Office', fact_sources=[current]))
        assert await page.locator('select').input_value() == 'West Office'
    finally:
        await runner.close()


@pytest.mark.asyncio
async def test_ai_wording_notice_must_cover_the_whole_control(store, application_site):
    url, _ = application_site
    jid, _ = store.upsert_job(dict(company='Crow Labs', title='Engineer', url=url))
    runner = BrowserRunner(store, None, Gmail(store), allow_local=True)
    answers.save_clean(store, knowledge.AI_NOTICE_PERMISSION, 'Yes')
    notice = 'I acknowledge the AI-assisted application wording notice'
    try:
        page = (await runner.session(jid))['page']
        await page.set_content(f"""
            <label>{notice}.<input type="checkbox" required></label>
            <label>{notice} and permit future use of my personal information.<input type="checkbox" required></label>
            <fieldset><legend>{notice}</legend>
            <label>Reuse my application for future vacancies<input type="checkbox" required></label></fieldset>""")
        assert await runner.fill_known(jid, await runner.observe(jid), Profile())
        assert await page.locator('input').evaluate_all('inputs => inputs.map(e => e.checked)') == [True, False, False]
    finally:
        await runner.close()


@pytest.mark.asyncio
async def test_current_citation_does_not_authorize_an_unrelated_revised_choice(store, application_site):
    url, _ = application_site
    jid, _ = store.upsert_job(dict(company='Crow Labs', title='Engineer', url=url))
    runner = BrowserRunner(store, None, Gmail(store), allow_local=True)
    question = 'Which shift do you work?'
    answers.save_clean(store, question, 'Morning')
    answers.save_clean(store, question, 'Evening')
    source = knowledge.search(store, question)['evidence'][0]['source']
    try:
        page = (await runner.session(jid))['page']
        await page.set_content(f'<label>{question}<select><option value="">Choose</option><option>Morning shift</option><option>EVENING</option></select></label>')
        target = (await runner.observe(jid))['controls'][0]['id']
        action = dict(action='select', target=target, fact_sources=[source])
        with pytest.raises(ValueError):
            await runner.action(jid, dict(action, value='Morning shift'))
        assert not await page.locator('select').input_value()
        await runner.action(jid, dict(action, value='EVENING'))
        assert await page.locator('select').input_value() == 'EVENING'
    finally:
        await runner.close()


def test_citation_identifies_the_answer_read_before_a_concurrent_edit(store):
    question = 'Which shift do you work?'
    answers.save_clean(store, question, 'Day')
    answers.save_clean(store, question, 'Night')
    before = knowledge.AnswerBank(store)
    answers.save_clean(store, question, 'Evening')
    planned = knowledge.search(store, question, bank=before)['evidence'][0]
    current = knowledge.search(store, question)['evidence'][0]
    assert 'Night' in planned['text'] and 'Evening' in current['text']
    assert planned['source'] != current['source']


@pytest.mark.asyncio
async def test_notice_scope_includes_accessible_and_visible_group_conditions(store, application_site):
    url, _ = application_site
    jid, _ = store.upsert_job(dict(company='Crow Labs', title='Engineer', url=url))
    runner = BrowserRunner(store, None, Gmail(store), allow_local=True)
    answers.save_clean(store, knowledge.AI_NOTICE_PERMISSION, 'Yes')
    notice = 'I acknowledge the AI-assisted application wording notice'
    terms = 'Share my details with outside recruiters.'
    try:
        page = (await runner.session(jid))['page']
        await page.set_content(f"""
            <div><label>{notice}<input type="checkbox" aria-describedby="hint"></label>
                <small id="hint">Required</small></div>
            <div><label>{notice}<input type="checkbox" aria-describedby="hint terms"></label></div>
            <div><label>{notice}<input type="checkbox" aria-description="{terms}"></label></div>
            <fieldset aria-describedby="terms"><legend>{notice}</legend>
                <label>Yes<input type="checkbox"></label></fieldset>
            <fieldset><legend>{notice}</legend><p>{terms}</p>
                <label>Yes<input type="checkbox"></label></fieldset>
            <div><label>{notice}<input type="checkbox"></label><p>{terms}</p></div>
            <p id="terms">{terms}</p>""")
        observed = await runner.observe(jid)
        assert await runner.fill_known(jid, observed, Profile())
        assert await page.locator('input').evaluate_all('inputs => inputs.map(e => e.checked)') == [
            True, False, False, False, False, False]
        await page.locator('#hint').evaluate('(e, text) => e.textContent = text', terms)
        await page.locator('input').first.uncheck()
        with pytest.raises(ValueError):
            await runner.action(jid, dict(action='check', target=observed['controls'][0]['id'], value='true'))
        assert not await page.locator('input').first.is_checked()
    finally:
        await runner.close()


@pytest.mark.asyncio
async def test_unwrapped_group_condition_blocks_a_standalone_notice(store, application_site):
    url, _ = application_site
    jid, _ = store.upsert_job(dict(company='Crow Labs', title='Engineer', url=url))
    browser = BrowserRunner(store, None, Gmail(store), allow_local=True)
    answers.save_clean(store, knowledge.PRIVACY_PERMISSION, 'Accept')
    try:
        page = (await browser.session(jid))['page']
        await page.set_content("""<fieldset><legend>Application privacy notice</legend>
            You also permit retention for other positions.
            <label>Yes<input type="radio" required></label></fieldset>""")
        control = (await browser.observe(jid))['controls'][0]
        with pytest.raises(ValueError):
            await browser.action(jid, dict(action='check', target=control['id'], value='true'))
        assert not await page.locator('input').is_checked()
    finally:
        await browser.close()
