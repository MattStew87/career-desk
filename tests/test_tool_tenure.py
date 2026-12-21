import pytest
from app.experience_policy import tool_tenure_gap


def gap(quote,texts,kind='level'):
 evidence=[{'source':str(i),'text':t} for i,t in enumerate(texts)]
 return tool_tenure_gap({'kind':kind,'status':'supported','posting_quote':quote,'candidate_sources':[r['source'] for r in evidence]},evidence)


@pytest.mark.parametrize('quote',['Two years using Python and SQL.','Two years in a Python/SQL role.','Two years working with Python and SQL or equivalent apprenticeship.'])
def test_generic_software_years_and_short_tool_role_are_not_tool_duration(quote):
 assert gap(quote,['How many years of professional software engineering experience?\nAnswer: 2','Example Apr 2025 – Nov 2026\nSoftware Engineer\nBuilt Python and SQL pipelines.'])


@pytest.mark.parametrize('text',[
 'How many years of Python experience?\nAnswer: 2',
 'I have three years of Python development experience.',
 'Example Jan 2020 – Jan 2023\nSoftware Engineer\nBuilt Python services.',
])
def test_explicit_or_scoped_dated_tool_duration_is_accepted(text):
 assert not gap('Two years using Python.',[text])


def test_long_sql_role_cannot_lend_its_dates_to_short_python_role():
 text='First Jan 2020 – Jan 2023\nData Analyst\nBuilt SQL analytics.\nSecond Apr 2025 – Nov 2026\nSoftware Engineer\nBuilt Python services.'
 assert gap('Two years using Python.',[text])


def test_professional_requirement_does_not_borrow_personal_project_duration():
 assert gap('Two years production Python.',['PROJECTS\nExample Jan 2020 – Jan 2023\nBuilt Python services.'])
 assert gap('Two years production Python.',['How many years of Python experience?\nAnswer: 2'])


def test_preferred_tools_and_generic_or_pathway_remain_eligible():
 assert not gap('Two years Python preferred.',['Generic software experience.'])
 assert not gap('Two years in Python or backend development.',['Generic software experience.'])


def test_broad_sql_alternative_accepts_documented_freelance_sql_period():
 assert not gap('Two years Python or SQL data work.',['Example Dec 2021 – May 2024\nFreelance Data Analyst\nBuilt SQL analytics.'])


def test_apprenticeship_alternative_needs_actual_duration_not_a_negated_mention():
 assert gap('Two years Python or equivalent apprenticeship.',['I never completed an apprenticeship.'])
 assert not gap('Two years Python or equivalent apprenticeship.',['I completed a three-year apprenticeship.'])


@pytest.mark.parametrize('quote',[
 'Three years of operations technology or eighteen months writing Python that runs in production.',
 'Required 2–4 years of programming experience, including Python or a similar backend language.',
 'At least one year in Python or a comparable backend.',
])
def test_mixed_units_general_experience_and_comparable_alternatives_are_not_python_minima(quote):
 assert not gap(quote,['How many years of professional software engineering experience?\nAnswer: 2'])


def test_sql_in_enumerated_or_list_can_satisfy_the_alternative():
 assert not gap('Two years of Python, SQL or cloud data work.',['Example Dec 2021 – May 2024\nFreelance Data Analyst\nBuilt SQL analytics.'])
