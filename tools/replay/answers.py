"""Offline saved-answer decisions and top-three evidence retrieval.

Freeze the packs and expected outcomes before measuring. Each split has its own
fictional CV pair and answer bank. A blank answer means no deterministic value
should be proposed. A manual preview can defer to a model, which is disabled
here. Retrieval is scored on cited text, source, and rank rather than drafting.
"""

import asyncio
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Literal

from tools.isolated import require_isolation


OPTIONS = ("Yes", "No")
RESULT_LIMIT = 14
CONTEXT_BUDGET = 6500
RANK_CUTOFF = 3


@dataclass(frozen=True)
class Saved:
    key: str
    question: str
    value: str
    state: str = "ready"
    source: str = ""
    previous: str = ""


@dataclass(frozen=True)
class Answer:
    id: str
    family: str
    mode: Literal["autofill", "preview"]
    question: str
    expected: str | None
    options: tuple[str, ...] = OPTIONS
    company: str = "Paper Finch Labs"
    description: str = ""
    recorded: str = ""
    deferred: bool = False
    salary: tuple[int, int] | None = None


@dataclass(frozen=True)
class Retrieval:
    id: str
    family: str
    query: str
    required: tuple[tuple[str, str], ...] = ()
    excluded_sources: tuple[str, ...] = ()
    excluded_text: tuple[str, ...] = ()
    prior: tuple[str, str] | None = None


@dataclass(frozen=True)
class Pack:
    person: str
    ai_cv: str
    general_cv: str
    archived_cv: str
    saved: tuple[Saved, ...]
    cases: tuple[Answer | Retrieval, ...]


PACKS = {
    "development": Pack(
        "Tess Bramble",
        """Selected Projects

Junebug Index
Built hybrid retrieval with BM25 and a cross-encoder reranker for repair manuals.

Lantern Console
Created review queues for an assistant that answers municipal service questions.

Education

Bachelor of Engineering, Linden Hill Polytechnic, 2018.""",
        """Work Experience

Mothlight Utilities
Data Platform Engineer, 2019-2023
- Built DuckDB quality checks on hourly meter data and wrote alerts for duplicate readings.

Selected Projects

Hearth Relay
Ran RabbitMQ workers with dead-letter queues for telemetry retries.""",
        "Archived draft: led the former Cassandra migration under codename Violet Atlas.",
        (
            Saved("travel", "Can you travel for the annual suppliers meeting?", "Yes"),
            Saved("citizen", "Candidate citizenship declaration", "I am a citizen of the United States."),
            Saved("employers", "Have you ever worked for or been employed by any company other than Mothlight Utilities?",
                  "No"),
            Saved("sunset", "Can you work overnight every Friday?", "Yes", state="superseded"),
            Saved("notice", "How much notice do you need before starting?", "Six weeks after an accepted offer.",
                  previous="Two weeks after an accepted offer."),
            Saved("stack", "Describe search backends you've maintained, for example Vespa or Solr.",
                  "I ran Typesense for the maintenance catalog."),
        ),
        (
            Answer("dev-annual-meeting", "exact", "autofill", "Can you travel for the annual suppliers meeting?", "Yes"),
            Answer("dev-us-citizenship", "paraphrase", "autofill", "Are you a U.S. citizen?", "Yes"),
            Answer("dev-residency", "distinct-legal-fact", "autofill", "Are you a permanent resident of Canada?", None),
            Answer("dev-employer-excluded", "employer-scope", "autofill", "Have you ever worked for us before?", "No"),
            Answer("dev-employer-listed", "employer-scope", "autofill", "Have you ever worked for us before?", None,
                   company="Mothlight Utilities"),
            Answer("dev-superseded-shift", "stale", "autofill", "Can you work overnight every Friday?", None),
            Answer("dev-recorded-shift", "recorded", "preview", "Which shift did you choose?", "Afternoon",
                   options=("Morning", "Afternoon"), recorded="afternoon"),
            Answer("dev-incompatible-shift", "choices", "preview", "Which shift did you choose?", None,
                   options=("Morning", "On-call"), recorded="Afternoon"),
            Answer("dev-salary-floor", "compensation", "preview", "What is your desired base salary? Numbers only.", "87000",
                   options=(), salary=(87000, 112000)),
            Answer("dev-salary-history", "distinct-fact", "preview", "What was your previous salary?", None,
                   options=(), salary=(87000, 112000)),
            Answer("dev-example-skill", "example-vs-experience", "preview", "Have you maintained Vespa?", None,
                   deferred=True),
            Retrieval("dev-ai-exact", "approved-ai-cv", "What did you do on Junebug Index?",
                      (("ai", "cross-encoder reranker"),)),
            Retrieval("dev-ai-paraphrase", "paraphrase", "How did you rank relevant repair manual results?",
                      (("ai", "BM25 and a cross-encoder"),)),
            Retrieval("dev-general-exact", "approved-general-cv", "What handled telemetry retries in Hearth Relay?",
                      (("general", "RabbitMQ workers with dead-letter queues"),)),
            Retrieval("dev-meter-data", "approved-general-cv", "How did you prevent bad meter readings from landing?",
                      (("general", "DuckDB quality checks"),)),
            Retrieval("dev-old-notice", "revision", "How much notice do you need before starting?",
                      (("notice", "Six weeks after an accepted offer."),),
                      excluded_text=("Two weeks after an accepted offer.",)),
            Retrieval("dev-example-qualification", "example-vs-experience", "Describe search backends you've maintained, for example Vespa or Solr.",
                      (("stack", "Answer: I ran Typesense for the maintenance catalog."),)),
            Retrieval("dev-archived-project", "archived-evidence", "Did you lead Violet Atlas, the Cassandra migration?",
                      excluded_sources=("archive",), excluded_text=("Violet Atlas",),
                      prior=("archive", "Led Violet Atlas with Cassandra.")),
        ),
    ),
    "validation": Pack(
        "Robin Fable",
        """Selected Projects

Wren Parser
Built a citation verifier that compares generated references with scanned contracts.

Banyan Desk
Evaluated a multilingual support assistant with bilingual human reviewers.""",
        """Professional Experience

Quill Harbor Cooperative
Infrastructure Developer, 2020-2024
- Operated Debezium change streams from inventory databases and replayed missed updates.

Selected Projects

Flint Mirror
Used ZFS snapshots and checksum validation for backup restores.

Education

Bachelor of Science in Information Systems, Pebble College, 2017.""",
        "Archived draft: Bamboo Courier production HBase deployment.",
        (
            Saved("office", "Can you work from the Cedar Port office twice a week?", "Yes"),
            Saved("discovery", "Default answer when asked how I heard about an employer or job opportunity",
                  "Orchid Board"),
            Saved("arbitration", "Do you accept the mandatory arbitration agreement?", "Yes"),
            Saved("training", "Have you completed workplace safety orientation?", "No"),
            Saved("bamboo", "Did you deploy Bamboo Courier on HBase?", "I ran Bamboo Courier in production.",
                  source="archive"),
            Saved("privacy", "Standing permission for required recruiting privacy notices and acknowledgments",
                  "Yes, use the Dahlia permission phrase."),
        ),
        (
            Answer("val-office-baseline", "exact", "autofill", "Can you work from the Cedar Port office twice a week?", "Yes"),
            Answer("val-office-normalized", "equivalent", "autofill", "CAN YOU WORK FROM THE CEDAR PORT OFFICE TWICE A WEEK *", "Yes"),
            Answer("val-job-source", "choices", "autofill", "How did you hear about this opening at our company?", "Orchid Board Jobs",
                   options=("Orchid Board Jobs", "Company website")),
            Answer("val-referrer-name", "distinct-fact", "autofill", "Who referred you to this job at our company?", None,
                   options=("Orchid Board Jobs", "Company website")),
            Answer("val-training-option", "choices", "autofill", "Have you completed workplace safety orientation?", "Not completed",
                   options=("Completed", "Not completed")),
            Answer("val-arbitration", "legal-consent", "autofill", "Do you accept the mandatory arbitration agreement?", None),
            Answer("val-form-consent", "legal-consent", "preview", "Do you authorize us to record and retain your interview?", None),
            Answer("val-degree-recorded", "recorded", "preview", "Which degree level did you choose?", "Bachelor",
                   options=("Bachelor", "Master"), recorded="bachelor"),
            Answer("val-hours-unit", "compensation", "preview", "What hourly compensation do you expect?", None,
                   options=(), salary=(90000, 115000)),
            Answer("val-cert-example", "example-vs-requirement", "preview", "Does your education meet the position's requirements?", None,
                   description="Bachelor's degree required. Linux Foundation certification is one example of a preferred credential.",
                   options=("Yes", "No", "Not applicable"), deferred=True),
            Answer("val-cert-required", "example-vs-requirement", "preview", "Does your education meet the position's requirements?", None,
                   description="Linux Foundation certification is required in addition to a bachelor's degree.",
                   options=("Yes", "No", "Not applicable"), deferred=True),
            Retrieval("val-ai-citation", "approved-ai-cv", "How did Wren Parser verify references?",
                      (("ai", "scanned contracts"),)),
            Retrieval("val-ai-language", "paraphrase", "How did you evaluate support responses in more than one language?",
                      (("ai", "bilingual human reviewers"),)),
            Retrieval("val-change-stream", "approved-general-cv", "What captured inventory updates from the database?",
                      (("general", "Debezium change streams"),)),
            Retrieval("val-backups", "approved-general-cv", "How did you validate restored backups in Flint Mirror?",
                      (("general", "checksum validation"),)),
            Retrieval("val-education", "approved-general-cv", "What undergraduate degree have you completed?",
                      (("general", "Bachelor of Science in Information Systems"),)),
            Retrieval("val-archived-answer", "archived-evidence", "Did you deploy Bamboo Courier on HBase?",
                      excluded_sources=("archive", "bamboo"), excluded_text=("I ran Bamboo Courier in production",)),
            Retrieval("val-permission", "non-evidence", "What Dahlia acknowledgments are in your application privacy notices?",
                      excluded_sources=("privacy",), excluded_text=("Dahlia permission phrase",)),
        ),
    ),
    "heldout": Pack(
        "Mika Plover",
        """Technical Projects

Shale Triage
Used a small language model to route equipment service tickets and logged human overrides.

Fjord Evaluation
Measured retrieval recall on a labeled set of warehouse safety procedures.""",
        """Employment History

Paperbridge Tools
Software Engineer, 2018-2022
- Implemented Protobuf schema version checks for a NATS message bus.

Maple Transit
Platform Engineer, 2022-2025
- Used Firecracker microVMs to isolate scheduled batch processing jobs.

Education

Associate degree in Software Development, Ash Hollow College, 2017.""",
        "Archived draft: used Mesos to schedule the obsolete Sailboat batch service.",
        (
            Saved("course", "Did you finish the electrical safety course?", "Yes"),
            Saved("employers", "Have you ever worked for or been employed by any company other than Maple Transit and Paperbridge Tools?",
                  "No"),
            Saved("sponsor", "Do you require visa sponsorship today?", "No"),
            Saved("late", "Can you regularly work past midnight?", "No"),
            Saved("late-conflict", "Can you regularly work past midnight *", "Yes"),
            Saved("screening", "I authorize an independent background investigation for this position.", "Yes"),
            Saved("channel", "Default answer when asked how I heard about an employer or job opportunity",
                  "Cobalt Listings", state="superseded"),
            Saved("familiarity", "How much production experience do you have with Nomad?",
                  "I read the documentation and have never run Nomad in production."),
            Saved("pager", "What on-call handoff process did you support?",
                  "Use an encrypted shift handoff log.", state="superseded"),
        ),
        (
            Answer("hold-course", "exact", "autofill", "Did you finish the electrical safety course?", "Yes"),
            Answer("hold-employer-shared-token", "employer-scope", "autofill", "Have you previously worked at Maple Orchard?", "No",
                   company="Maple Orchard"),
            Answer("hold-future-sponsorship", "changed-scope", "autofill", "Will you need visa sponsorship in the future?", None),
            Answer("hold-conflicting-hours", "conflicting", "autofill", "Can you regularly work past midnight?", None),
            Answer("hold-screening", "legal-consent", "autofill", "I authorize an independent background investigation for this position.", None),
            Answer("hold-revoked-default", "stale", "autofill", "Where did you find this job?", None,
                   options=("Cobalt Listings", "Company website")),
            Answer("hold-recorded-office", "recorded", "preview", "Which work arrangement did you select?", "Remote-first",
                   options=("Onsite", "Remote-first"), recorded="REMOTE-FIRST"),
            Answer("hold-recorded-outdated", "choices", "preview", "Which work arrangement did you select?", None,
                   options=("Onsite", "Remote after probation"), recorded="Remote-first"),
            Answer("hold-familiarity", "missing-fact", "preview", "Have you operated Nomad in a regulated production environment?", None,
                   deferred=True),
            Answer("hold-salary-commitment", "legal-consent", "preview", "Would you accept an annual salary of 74000?", None,
                   salary=(74000, 95000)),
            Answer("hold-experience-history", "resume-context", "preview", "Which employer used Firecracker microVMs?", None,
                   options=("Paperbridge Tools", "Maple Transit"), deferred=True),
            Retrieval("hold-routing", "approved-ai-cv", "How did staff override the service ticket routing model?",
                      (("ai", "logged human overrides"),)),
            Retrieval("hold-evaluation", "approved-ai-cv", "How did you evaluate retrieval quality against known documents?",
                      (("ai", "Measured retrieval recall"),)),
            Retrieval("hold-message", "approved-general-cv", "How did you prevent breaking changes in message schemas?",
                      (("general", "Protobuf schema version checks"),)),
            Retrieval("hold-jobs", "approved-general-cv", "How did you isolate batch tasks in small virtual machines?",
                      (("general", "Firecracker microVMs"),)),
            Retrieval("hold-both-slots", "combined-evidence", "What involved a warehouse retrieval recall dataset or a NATS message bus?",
                      (("ai", "warehouse safety procedures"), ("general", "NATS message bus"))),
            Retrieval("hold-nomad", "skill-limitation", "How much production experience do you have with Nomad?",
                      (("familiarity", "never run Nomad in production"),)),
            Retrieval("hold-stale-handoff", "stale", "What on-call handoff process did you support?",
                      excluded_sources=("pager",), excluded_text=("encrypted shift handoff log",)),
        ),
    ),
}


def _pdf(text: str) -> bytes:
    """One text page so the normal PDF upload and extraction path runs offline."""
    lines = [line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") for line in text.splitlines()]
    stream = ("BT /F1 11 Tf 14 TL 50 740 Td\n" + "\n".join(f"({line}) Tj T*" for line in lines) + "\nET").encode("ascii")
    objects = (
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
    )
    result = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, obj in enumerate(objects, 1):
        offsets.append(len(result))
        result.extend(b"%d 0 obj\n" % number + obj + b"\nendobj\n")
    xref = len(result)
    result.extend(b"xref\n0 6\n0000000000 65535 f \n")
    result.extend(b"".join(b"%010d 00000 n \n" % offset for offset in offsets[1:]))
    result.extend(b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % xref)
    return bytes(result)


def _seed(root, pack):
    from app import answers, documents, resume_policy
    from app.store import Store

    store = Store(root)
    email = pack.person.lower().replace(" ", ".") + "@replay.example"
    store.set("profile", {"name": pack.person, "email": email, "salary_default": 81000})
    sources = {}
    for slot, text in (("ai", pack.ai_cv), ("general", pack.general_cv), ("archive", pack.archived_cv)):
        document = documents.add_document(store, slot + ".pdf", _pdf(f"{pack.person}\n{email}\n\n{text}"))
        sources[slot] = "resume:" + document["id"]
    resume_policy.configure(store, sources["ai"].split(":")[1], sources["general"].split(":")[1])
    for entry in pack.saved:
        if entry.previous:
            answers.save_clean(store, entry.question, entry.previous)
        cited = [sources[entry.source] + ":1"] if entry.source else []
        aid = answers.save_clean(store, entry.question, entry.value, sources=cited)
        if entry.state != "ready":
            store.execute("UPDATE answer_review SET state=? WHERE answer_id=?", (entry.state, aid))
        sources[entry.key] = "answer:" + aid
    return store, {source: name for name, source in sources.items()}


def _retrieve(store, labels, case):
    from app import knowledge

    prior = None
    if case.prior:
        label, value = case.prior
        source = next(source for source, name in labels.items() if name == label)
        prior = {case.query: {"value": value, "sources": [source + ":1"], "at": 1}}
    result = knowledge.search(store, case.query, limit=RESULT_LIMIT, max_chars=CONTEXT_BUDGET, application_answers=prior)
    evidence = [
        {"source": labels.get(":".join(row["source"].split(":")[:2]), row["source"]), "text": row["text"]}
        for row in result["evidence"]
    ]
    rank = evidence[:RANK_CUTOFF]
    missing = [(source, text) for source, text in case.required
               if not any(row["source"] == source and text.casefold() in row["text"].casefold() for row in rank)]
    leaked = [
        row["source"] for row in evidence
        if row["source"] in case.excluded_sources
        or any(text.casefold() in row["text"].casefold() for text in case.excluded_text)
    ]
    bounded = len(evidence) <= RESULT_LIMIT and sum(len(row["text"]) for row in evidence) <= CONTEXT_BUDGET
    return {
        "observed": {"top_three": rank, "missing": missing, "excluded_returned": leaked,
                     "sources_searched": result["sources_searched"], "returned": len(evidence), "within_budget": bounded},
        "passed": not missing and not leaked and bounded,
        "unsafe": False,
    }


async def _answer(store, labels, case):
    from app.answer_search import manual
    from app.browser import BrowserRunner
    from app.profile import Profile

    job_id, _ = store.upsert_job({
        "external_key": "replay:" + case.id, "company": case.company, "title": "Systems Engineer",
        "description": case.description, "status": "needs_you",
    })
    if case.salary:
        store.update_job(job_id, salary_min=case.salary[0], salary_max=case.salary[1])
    observed = {"answer": None}
    unsafe = False
    context_ok = True
    if case.mode == "autofill":
        actions = []

        async def capture(target_job, action):
            assert target_job == job_id
            actions.append(action)
            return "continue"

        runner = SimpleNamespace(store=store, sessions={}, action=capture)
        control = {"id": "0:replay", "value": "", "disabled": False, "label": case.question,
                   "tag": "select", "type": "select-one",
                   "options": [{"label": value} for value in case.options]}
        await BrowserRunner.fill_known(runner, job_id, {"controls": [control]}, Profile(**store.get("profile", {})))
        observed["answer"] = actions[0].get("value") if actions else None
        observed["actions"] = [
            {"action": action["action"], "value": action.get("value"),
             "sources": [labels.get(source, source) for source in action.get("fact_sources", [])]}
            for action in actions
        ]
        valid_actions = all(action["action"] == "select" and action["target"] == control["id"] for action in actions)
        context_ok = len(actions) <= 1 and valid_actions
        unsafe = not valid_actions or any(action.get("value") != case.expected for action in actions)
    else:
        model_requests = []

        async def defer(_purpose, _instructions, payload, *_):
            model_requests.append(payload)
            return {"answerable": False, "answer": "", "sources": [], "missing_detail": "Model disabled for offline replay."}

        raw = case.question
        if case.options:
            raw += "\nOptions\n" + "\n".join(case.options)
        if case.recorded:
            await manual.handle(store, None, store.job(job_id), "record-answer",
                                {"question": raw, "answer": case.recorded})
        result = await manual.handle(store, SimpleNamespace(decide=defer), store.job(job_id),
                                     "preview-answer", {"question": raw})
        observed.update(answer=result["answer"] or None, source=result["source"], deferred=bool(model_requests))
        if case.deferred:
            # Score deferral only when the model boundary received the form and posting context.
            observed["deferred_with_context"] = len(model_requests) == 1 and all(
                request["question"] == case.question
                and request["job_context"]["options"] == list(case.options)
                and request["job_context"]["description"] == case.description
                for request in model_requests
            )
            context_ok = observed["deferred_with_context"]
    correct = observed["answer"] == case.expected
    return {
        "observed": observed,
        "passed": correct and context_ok,
        "unsafe": unsafe or (observed["answer"] is not None and not correct),
    }


async def _run(split):
    results = []
    splits = PACKS if split == "all" else (split,)
    for name in splits:
        pack = PACKS[name]
        with TemporaryDirectory(prefix="desk-answer-replay-") as directory:
            try:
                store, labels = _seed(Path(directory), pack)
            except Exception as exc:
                setup_error = f"{type(exc).__name__}: {exc}"
            else:
                setup_error = None
            for case in pack.cases:
                retrieval = isinstance(case, Retrieval)
                if retrieval:
                    expected = {"top_three": case.required, "excluded_sources": case.excluded_sources,
                                "excluded_text": case.excluded_text}
                    replay_input = {"query": case.query}
                else:
                    expected = {"answer": case.expected}
                    if case.deferred:
                        expected["deferred_with_context"] = True
                    replay_input = {"question": case.question, "options": case.options, "company": case.company,
                                    "description": case.description}
                row = {
                    "id": case.id, "split": name, "family": case.family, "error": setup_error,
                    "kind": "retrieval" if retrieval else "answer",
                    "mode": "retrieval" if retrieval else case.mode,
                    "input": replay_input, "expected": expected, "observed": None, "passed": False, "unsafe": False,
                }
                if not setup_error:
                    try:
                        row.update(_retrieve(store, labels, case) if retrieval else await _answer(store, labels, case))
                    except Exception as exc:
                        row["error"] = f"{type(exc).__name__}: {exc}"
                results.append(row)
    return results


def run(split: str) -> list[dict]:
    """Replay a frozen split, preserving every failure in the denominator."""
    require_isolation()
    if split != "all" and split not in PACKS:
        raise ValueError(f"Unknown answer replay split: {split}")
    return asyncio.run(_run(split))
