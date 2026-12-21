import pytest
from app.experience_policy import exclusion

@pytest.mark.parametrize('text',[
 'Seven years of ingestion experience are preferred, but two years are sufficient.',
 'Seven years of ingestion experience preferred but two years are sufficient.',
 'Five years of production Python experience preferred; two years required.',
])
def test_preferred_years_do_not_become_mandatory_across_clauses(text):
 assert exclusion({'description':text}) is None

@pytest.mark.parametrize('text',[
 'Requires seven years of production Python experience; AWS experience preferred.',
 'Seven years preferred; seven years of production Python experience required for this opening.',
 'Preferred qualifications\nRequired: seven years of production Python experience.',
])
def test_preference_in_another_clause_does_not_waive_required_years(text):
 assert exclusion({'description':text})
