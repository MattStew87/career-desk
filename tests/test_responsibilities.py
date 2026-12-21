"""Unusual job titles may describe production ownership. The model still judges primary work."""
import pytest

from app import discovery, matching, roles
from app.profile import Profile


def posting(title, text):
    return dict(title=title, company='Example Co', location='', description=text)


@pytest.mark.parametrize('title,text', [
    ('Data Operations Associate', 'Implement versioned ingestion jobs for new account exports.'),
    ('Technical Operations Specialist', 'Build dispatchers for account approval requests.'),
    ('Support Engineer, Automation', 'Wire ticket and customer APIs into a single approval workflow.'),
    ('Enterprise Applications Engineer', 'Connect employee onboarding systems and automate invoicing.'),
    ('Batch Processing Engineer', 'Repair batch jobs and validate source records with Python.'),
    ('Backend Engineer', 'Maintain reliable change data capture and schema evolution.'),
    ('Integration Engineer', 'Build connectors for customer finance system synchronization.'),
    ('Business Systems Analyst', 'Write Python services that reconcile invoices via APIs.'),
    ('Workflow Engineer', 'Design a workflow that routes account changes to human reviewers.'),
    ('Developer', 'Instrument retrieval quality and trace tool calls for the production assistant.'),
    ('Business Systems Programmer', 'Implement an API service that syncs invoices with purchasing.'),
    ('Software Engineer', 'Deliver warehouse change feeds. Backfill lost events and reconcile partitions.'),
    ('Data Services New Graduate', 'Design a restore service for vendor data files. Own schema validation.'),
    ('Cloud Engineer', 'Ship a retrieval service backed by managed embeddings for the support desk.'),
    ('Applications Developer', 'Build internal systems for employee access provisioning.'),
    ('Support Engineer', 'Implement routing logic for access requests and case adjustments.'),
])
def test_production_ownership_reaches_evaluation(title, text):
    job = posting(title, text)
    assert roles.title_candidate(title)
    assert discovery._screen([job], Profile().model_dump(), True)[0]
    assert not matching.hard_exclusion(job, Profile().model_dump())


@pytest.mark.parametrize('title,text', [
    ('Data Analyst', 'Prepare weekly trend reports and KPI summaries.'),
    ('Customer Support Specialist', 'Personally handle account approval requests.'),
    ('Technical Operations Specialist', 'Process invoices using the existing approval workflow.'),
    ('Support Engineer', 'Close tickets manually and train end users.'),
    ('Workflow Consultant', 'Give demos to prospects. Maintain relationships with buyers.'),
    ('Data Operations Associate', 'Input vendor forms and manually check monthly statements.'),
    ('Automation Engineer', 'Configure PLC hardware on the industrial assembly line.'),
    ('Business Systems Analyst', 'Interview staff, run reports and write policy guidance.'),
    ('Business Systems Analyst', 'Prepare weekly reports and interview users. Prior SQL knowledge is preferred.'),
    ('Technical Operations Specialist', 'Our engineering team builds connectors. Your duties are manual data entry and customer calls.'),
    ('Support Engineer', 'The engineers build connectors. You will close support tickets manually.'),
    ('Machine Learning Engineer', 'Build AI applications and train transformer models.'),
    ('QA Automation Engineer', 'Implement data ingestion jobs to test the web application.'),
    ('Senior Data Platform Engineer', 'Implement data ingestion jobs.'),
    ('Business Systems Programmer', 'Train users in our ticketing software.'),
    ('Operations Analyst', 'Maintain project status dashboards and publish weekly reports.'),
    ('Data Engineer, QA Automation', 'Implement validation logic for UI testing.'),
    ('IT Technician', 'Manually install employee workstations and answer tickets.'),
    ('Product Engineer', 'Prototype CSS themes for editing a personal portfolio.'),
])
def test_scope_is_retained(title, text):
    assert not discovery._screen([posting(title, text)], Profile().model_dump(), True)[0]
