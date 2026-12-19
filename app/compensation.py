"""Annual USD base pay. Screening thresholds never belong in form evidence."""
import math
import re


EXCLUDED = 'Maximum base pay is below your minimum'
SELECTIVE = 'Maximum base pay is below your preferred minimum'
PAY_QUESTION = re.compile(r'\b(salary|salaries|compensation|remuneration|pay expectations?|desired pay|base pay)\b', re.I)


def amount(value):
    try:
        n = float(value)
    except (ValueError, TypeError):
        return None
    return n if math.isfinite(n) and n > 0 else None


def annual(job):
    """Keep a missing endpoint open. Do not annualize hourly or convert currencies."""
    currency = str(job.get('currency', 'USD')).strip().upper()
    period = str(job.get('salary_period', 'year')).strip().lower()
    if currency != 'USD' or period not in ('year', 'yearly', 'annual', 'annually', 'per year', 'per annum', 'yr'):
        return None
    low, high = amount(job.get('salary_min')), amount(job.get('salary_max'))
    if low and high and low > high:
        return None
    return low, high


def band(job, profile):
    bounds = annual(job)
    if not bounds or bounds[1] is None:
        return 'undisclosed'
    top = bounds[1]
    for field, label in (('salary_min', 'below_minimum'), ('salary_preferred_min', 'selective')):
        if top < profile.get(field, 0):
            return label
    low, high = profile.get('salary_target_low', 0), profile.get('salary_target_high', 0)
    if not 0 < low <= high:
        return 'unconfigured'
    if top < low:
        return 'acceptable'
    return 'target' if top <= high else 'above_target'


def published(job, result):
    """A structured source's pay and units stay together even if extraction omits them."""
    if any(amount(job.get(k)) for k in ('salary_min', 'salary_max')):
        same_units = bool(annual(job) and annual(result))
        for key in ('salary_min', 'salary_max'):
            if not same_units or amount(job.get(key)):
                result[key] = job.get(key)
        for key in ('currency', 'salary_period'):
            result[key] = job.get(key)
    elif result.get('salary_min') is None and result.get('salary_max') is None:
        for key in ('currency', 'salary_period'):
            result[key] = job.get(key)


def desired(job, profile):
    bounds = annual(job)
    if not bounds or not profile.salary_default:
        return None
    low, high = bounds
    number = max(profile.salary_default, math.ceil(low or 0))
    if high:
        number = min(number, math.floor(high))
    return number if number > 0 and number >= (low or 0) else None


def statement(profile):
    if not 0 < profile.salary_target_low <= profile.salary_target_high:
        return None
    return (f'I’m targeting an annual base salary of ${profile.salary_target_low:,}–${profile.salary_target_high:,}, '
            'depending on the scope of the role, benefits and overall compensation.')


def form_answer(question, job, profile, *, numeric=False):
    """Answer only straightforward expectations. Leave history, units and unusual terms open."""
    if not PAY_QUESTION.search(question):
        return None
    if re.search(r'\b(current|past|previous|last|history|total|equity|bonus|minimum|lowest|'
                 r'hour\w*|month\w*|daily|weekly|cad|gbp|eur|inr|aud|accept\w*|comfortable|willing)\b|[€£₹]', question, re.I):
        return None
    if not re.search(r'\b(expect\w*|desired|target\w*|seeking|looking for|requirement\w*)\b', question, re.I):
        return None
    if numeric or re.search(r'\b(single (number|amount|figure)|one (number|amount|figure)|numbers? only|numeric\w*|digits? only)\b', question, re.I):
        number = desired(job, profile)
        return str(number) if number is not None else None
    return statement(profile) if annual(job) else None
