"""Synthetic employers, job duties, and independent duplicate decisions."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Role:
    slug: str
    company: str
    title: str
    location: str
    work: str


ROLES = {
    'development': (
        Role('fenmarch', 'Fenmarch Labs', 'Data Platform Engineer', 'Boston, MA', 'migrate meter readings from nightly CSVs to a replayable ingestion service'),
        Role('sablecart', 'Sable Cart', 'Applied AI Engineer', 'Arlington, VA', 'build citation checks for a support assistant using the existing product catalog'),
        Role('bracket-reef', 'Bracket Reef', 'Analytics Infrastructure Engineer', 'Cambridge, MA', 'design incremental refreshes for hospital inventory dashboards'),
        Role('maple-coil', 'Maple Coil', 'Backend Engineer, Integrations', 'Washington, DC', 'sync regional permit applications and make document retries idempotent'),
        Role('lake-lantern', 'Lake Lantern', 'Data Engineer II', 'Somerville, MA', 'version shipping events and quarantine unmatched carrier codes'),
        Role('silver-loom', 'Silver Loom', 'AI Product Engineer', 'Alexandria, VA', 'add an audit screen for source citations in trade compliance reviews'),
        Role('juniper-angle', 'Juniper Angle', 'Search Engineer', 'Waltham, MA', 'improve ranking of maintenance manuals with a measured recall set'),
        Role('glade-finch', 'Glade Finch', 'Software Engineer, Data', 'Reston, VA', 'build tested webhook ingestion for restaurant point-of-sale systems'),
    ),
    'validation': (
        Role('north-chime', 'North Chime', 'AI Workflow Engineer', 'Falls Church, VA', 'route insurance claim summaries to a reviewer and track factual corrections'),
        Role('cinder-arch', 'Cinder Arch Systems', 'Data Reliability Engineer', 'Medford, MA', 'separate delayed billing events from failures in monthly reconciliation'),
        Role('copper-slate', 'Copper Slate', 'Associate Data Engineer', 'Bethesda, MD', 'build signed change feeds for the treasury operations data warehouse'),
        Role('monsoon-quill', 'Monsoon Quill', 'Software Engineer, AI Products', 'Quincy, MA', 'instrument retrieval quality for a vendor-contract assistant'),
        Role('amber-verge', 'Amber Verge', 'Platform Engineer, Streaming', 'Herndon, VA', 'reduce backlogs on livestock sensor queues during rural network outages'),
        Role('thistle-span', 'Thistle Span', 'Data Pipelines Engineer', 'Newton, MA', 'validate local road closure feeds before they reach commuter notifications'),
        Role('hollow-sail', 'Hollow Sail', 'Backend Software Engineer', 'Rockville, MD', 'develop redelivery and traceability for a mailroom scanning service'),
        Role('sugar-cove', 'Sugar Cove', 'Application Engineer, Automation', 'Burlington, MA', 'connect approval stages in a packaging quality workflow'),
    ),
    'heldout': (
        Role('oak-ripple', 'Oak Ripple', 'Data Infrastructure Developer', 'Brookline, MA', 'mirror vessel inspection records between customs and port operators'),
        Role('chalk-jet', 'Chalk Jet', 'Software Engineer, Applied AI', 'Fairfax, VA', 'deploy retrieval for transit dispatchers and measure missed route advisories'),
        Role('indigo-mast', 'Indigo Mast', 'Warehouse Platform Engineer', 'Dedham, MA', 'add schema enforcement for specimen courier events'),
        Role('sparrow-lock', 'Sparrow Lock', 'Data Backfill Engineer', 'McLean, VA', 'rebuild outage timestamps from out-of-order utility meter telemetry'),
        Role('sunset-gear', 'Sunset Gear', 'AI Integration Engineer', 'Lexington, MA', 'ground an actuator support assistant on revisioned field-service notes'),
        Role('winter-petal', 'Winter Petal', 'Software Engineer, Data Services', 'Silver Spring, MD', 'maintain quote data retention and create deterministic billing exports'),
        Role('moss-current', 'Moss Current', 'Data Systems Engineer', 'Watertown, MA', 'stream wind farm reliability data into equipment maintenance workflows'),
        Role('garnet-step', 'Garnet Step', 'Platform Software Engineer', 'Vienna, VA', 'add status tracing to live museum exhibition access pipelines'),
    ),
}

# Each family uses three different roles. Board routes are left/right, followed by
# the labeled opening relationship. Descriptions supply requisitions where shown.
DUPLICATE_CASES = {
    'development': (
        ('linkedin-comm-alias', 'linkedin/linkedin_alias', 'same', True),
        ('greenhouse-host-alias', 'greenhouse/greenhouse_alias', 'same', True),
        ('employer-aggregator-shared-ats', 'greenhouse/indeed', 'shared', True),
        ('linkedin-repost-same-copy', 'linkedin/linkedin', 'repost', True),
        ('legal-suffix-title-punctuation', 'linkedin/employer', 'format', True),
        ('employer-requisition-mirrored', 'employer/indeed', 'same', True),
        ('revision-with-same-requisition', 'employer/employer', 'edited', True),
        ('linkedin-separate-requisitions', 'linkedin/linkedin', 'requisition', False),
        ('description-template-separate-ids', 'indeed/indeed', 'requisition', False),
        ('subsidiary-name-with-same-copy', 'linkedin/employer', 'subsidiary', False),
        ('same-title-separate-onsite-locations', 'linkedin/indeed', 'location', False),
        ('engineer-versus-team-lead', 'greenhouse/linkedin', 'level', False),
        ('company-wide-application-link', 'employer/employer', 'shared_generic', False),
        ('two-teams-one-hiring-template', 'employer/linkedin', 'department', False),
    ),
    'validation': (
        ('indeed-click-wrapper', 'indeed/indeed_alias', 'same', True),
        ('ashby-application-suffix', 'ashby/ashby_alias', 'same', True),
        ('custom-to-ashby-shared-form', 'ashby/employer', 'shared', True),
        ('linkedin-repost-omits-location', 'linkedin/linkedin', 'missing_location', True),
        ('recruiter-copy-revised-summary', 'employer/indeed', 'edited', True),
        ('limited-name-variation', 'lever/linkedin', 'limited_name', True),
        ('city-and-state-abbreviation', 'linkedin/indeed', 'abbreviation', True),
        ('no-requisition-uncertain-openings', 'employer/employer', 'department', False),
        ('engineer-i-versus-engineer-iii', 'lever/indeed', 'grade', False),
        ('new-office-cannot-work-remotely', 'linkedin/greenhouse', 'location', False),
        ('shared-brand-regional-subsidiary', 'employer/employer', 'subsidiary', False),
        ('staffing-copies-for-different-clients', 'indeed/indeed', 'different_client', False),
        ('requisition-collision-different-employers', 'employer/greenhouse', 'same_req_other_employer', False),
        ('different-opening-same-function', 'ashby/ashby', 'requisition', False),
    ),
    'heldout': (
        ('employer-url-tracking-fragment', 'employer/employer_alias', 'same', True),
        ('lever-eu-apply-suffix', 'lever_eu/lever_eu_alias', 'same', True),
        ('two-board-ids-one-employer-form', 'linkedin/indeed', 'shared', True),
        ('linkedin-hr-title-reformatted', 'linkedin/linkedin', 'format', True),
        ('requisition-omitted-in-aggregator', 'employer/indeed', 'repost', True),
        ('updated-copy-with-unchanged-duties', 'ashby/employer', 'edited', True),
        ('remote-us-office-label', 'lever/linkedin', 'remote', True),
        ('different-platform-team-same-title', 'greenhouse/employer', 'department', False),
        ('adjacent-requisitions-active-together', 'indeed/greenhouse', 'requisition', False),
        ('remote-us-versus-canada', 'linkedin/linkedin', 'remote_conflict', False),
        ('same-title-different-daily-work', 'employer/ashby', 'department', False),
        ('job-id-distinguishes-shared-form-path', 'employer/employer', 'query_distinct', False),
        ('thin-listings-shared-template', 'linkedin/indeed', 'thin', False),
        ('same-office-different-grade', 'greenhouse/lever', 'grade', False),
    ),
}
