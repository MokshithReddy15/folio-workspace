"""Offline regression benchmark. Every run creates an isolated workspace."""
import json
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

import app as folio


RECORDS = {
    "courses.md": "Evening seminar -> assigned reading -> Amber Journal",
    "archive.md": "Amber Journal -> archived in -> Room Twelve",
    "product.md": "Cedar Project -> implemented by -> Import Engine",
    "ownership.md": "Import Engine -> maintained by -> Team Violet",
    "periods.csv": "Quarter,Revenue,Currency\nQ1,1300,INR\nQ2,1580,INR",
    "bench.py": "def batch_score(samples):\n    return sum(samples)",
    "research.md": "The latency experiment used a batch size of sixteen on the reference device.",
    "service.md": "Maintenance work on bearing B-17 used lot L-204.",
    "purchasing.csv": "Lot,Supplier\nL-204,Northline Supply",
}

# Each tuple names a source and a distinctive string in the required passage.
CASES = [
    ("Education", "Where is the reading for the evening seminar kept?",
     [("courses.md","Amber Journal"),("archive.md","Room Twelve")]),
    ("Code ownership", "Who maintains the software for the Cedar Project?",
     [("product.md","Import Engine"),("ownership.md","Team Violet")]),
    ("Financial period", "Q2 revenue in INR?", [("periods.csv","1580")]),
    ("Code symbol", "Where is batch_score defined?", [("bench.py","sum(samples)")]),
    ("Research", "What batch size did the latency experiment use?", [("research.md","sixteen")]),
    ("Engineering", "Which supplier supplied bearing B-17?",
     [("service.md","L-204"),("purchasing.csv","Northline Supply")]),
    ("Absent topic", "Zirconium isotope abundances?", []),
]


def _tutorial_text():
    sections = []
    for sec in range(4):
        lines = [f"# Tutorial Practice", f"## Section {sec + 1}", "NOTE PART ALL OUT CHECK"]
        for item in range(50):
            idx = sec * 50 + item + 1
            lines.append(f"Practice {idx:03d} -> exercises -> Topic {idx:03d}")
        sections.append("\n".join(lines))
    return "\n".join(sections)


COURSE_ITEMS = [
    ("Tutorial_Practice.md", _tutorial_text()),
    (
        "Lecture_Week4.md",
        "# Week 4 Lecture\n"
        "Boundary Value Analysis -> taught in -> Lecture Week 4\n"
        "Equivalence Partitioning -> practiced in -> Tutorial Practice\n"
        "Boundary value analysis tests edges of input partitions.",
    ),
    (
        "Course_Handout.md",
        "# Course Handout\n"
        "Boundary Value Analysis -> assessed in -> 2025 Exam\n"
        "State Transition -> assessed in -> 2025 Exam\n"
        "All syllabus topics map to lectures, tutorials, and past exams.",
    ),
    (
        "2024_Exam.md",
        "# 2024 Final Exam\n"
        "## Part A\n"
        "Question A24-1: Define black-box testing.\n"
        "2024 Exam -> includes -> Part A\n"
        "## Part B\n"
        "Question B24-1: Compare equivalence partitioning and boundary value analysis.\n"
        "2024 Exam -> tests -> Equivalence Partitioning",
    ),
    (
        "2025_Exam.md",
        "# 2025 Final Exam\n"
        "## Part A\n"
        "Question A25-1: List two white-box coverage metrics.\n"
        "2025 Exam -> includes -> Part A\n"
        "## Part B\n"
        "Question B25-1: Design boundary value test cases for an age input.\n"
        "Question B25-2: Construct a state transition table for login lockouts.\n"
        "2025 Exam -> tests -> Boundary Value Analysis",
    ),
]


def _ask(client, workspace_id, question):
    headers = {"X-Workspace-Request": "1"}
    result = client.post(f"/api/w/{workspace_id}/chat", json={"question": question}, headers=headers)
    if result.status_code != 200:
        raise RuntimeError(f"Chat returned {result.status_code}")
    payload = result.get_json()
    hits = []
    for ref in json.loads(payload["refs"]):
        passage = client.get(f"/api/w/{workspace_id}/evidence/{ref['id']}").get_json()
        hits.append((passage["name"], passage["loc"], passage["body"]))
    return payload, hits


def _create_workspace(client, name, items):
    headers = {"X-Workspace-Request": "1"}
    wid = client.post("/api/workspaces", json={"name": name}, headers=headers).get_json()["id"]
    for filename, body in items:
        folio.enqueue(wid, filename, body.encode("utf-8"))
    while folio.process_one():
        pass
    return wid


def _record(results, failures, label, passed, detail):
    results.append(label)
    print(f"{'PASS' if passed else 'FAIL'}  {label}: {detail}")
    if not passed:
        failures.append(label)


def _run_course_checks(client, failures, results):
    headers = {"X-Workspace-Request": "1"}
    empty_wid = client.post("/api/workspaces", json={"name": "Empty Course"}, headers=headers).get_json()["id"]
    forward_wid = _create_workspace(client, "Course Forward", COURSE_ITEMS)
    reverse_wid = _create_workspace(client, "Course Reverse", list(reversed(COURSE_ITEMS)))
    missing_items = [item for item in COURSE_ITEMS if not item[0].startswith("2025_")]
    missing_wid = _create_workspace(client, "Course Missing 2025", missing_items)

    # 1. Greeting handling (empty + populated workspace)
    empty_greet, empty_hits = _ask(client, empty_wid, "hi")
    pop_greet, pop_hits = _ask(client, forward_wid, "hey")
    greet_ok = (
        not empty_hits
        and not pop_hits
        and empty_greet.get("mode") == "Greeting"
        and pop_greet.get("mode") == "Greeting"
        and "No matching evidence" not in empty_greet.get("answer", "")
    )
    _record(
        results,
        failures,
        "Course greeting handling",
        greet_ok,
        f"empty={empty_greet.get('mode')}/{len(empty_hits)}, populated={pop_greet.get('mode')}/{len(pop_hits)}",
    )

    # 2. Dated exam section isolation
    _, part_b_hits = _ask(client, forward_wid, "List the 2025 Part B questions")
    iso_ok = (
        any(name == "2025_Exam.md" and "B25-1" in body and "B25-2" in body for name, _, body in part_b_hits)
        and not any(name == "2024_Exam.md" or "A25-1" in body for name, _, body in part_b_hits)
    )
    _record(
        results,
        failures,
        "Course dated exam section isolation",
        iso_ok,
        ", ".join(f"{n} [{loc}]" for n, loc, _ in part_b_hits) or "(empty)",
    )

    # 3. Mixed greeting + substantive dated query
    mixed_reply, mixed_hits = _ask(client, forward_wid, "Hi, list the 2025 Part B questions")
    mixed_ok = (
        mixed_reply.get("mode") != "Greeting"
        and any(name == "2025_Exam.md" and "B25-1" in body for name, _, body in mixed_hits)
        and not any(name == "2024_Exam.md" or "A25-1" in body for name, _, body in mixed_hits)
    )
    _record(
        results,
        failures,
        "Course mixed greeting query",
        mixed_ok,
        f"mode={mixed_reply.get('mode')}, hits={', '.join(n for n, _, _ in mixed_hits) or '(empty)'}",
    )

    # 4. Missing paper vs wrong year (no 2024 leak when 2025 is absent)
    missing_reply, missing_hits = _ask(client, missing_wid, "List the 2025 Part B questions")
    missing_text = missing_reply.get("answer", "").casefold()
    missing_reason = missing_reply.get("reason", "").casefold()
    missing_ok = (
        not missing_hits
        and "2025" in missing_text
        and ("missing" in missing_reason or "no " in missing_text or "missing" in missing_text or "not found" in missing_text)
    )
    _record(
        results,
        failures,
        "Course missing paper vs wrong year",
        missing_ok,
        f"hits={len(missing_hits)}, reason={missing_reason or '(none)'}",
    )

    # 5. Import-order invariance across retrieval and graph overview
    g_fwd = client.get(f"/api/w/{forward_wid}/graph?details=1").get_json()
    g_rev = client.get(f"/api/w/{reverse_wid}/graph?details=1").get_json()
    sig_fwd = {(e["a"], e["rel"], e["b"], e["name"]) for e in g_fwd["edges"]}
    sig_rev = {(e["a"], e["rel"], e["b"], e["name"]) for e in g_rev["edges"]}
    sources_fwd = {e["name"] for e in g_fwd["edges"]}
    sources_rev = {e["name"] for e in g_rev["edges"]}
    _, rev_part_b_hits = _ask(client, reverse_wid, "List the 2025 Part B questions")
    _, fwd_assess = _ask(client, forward_wid, "Where is Boundary Value Analysis assessed?")
    _, rev_assess = _ask(client, reverse_wid, "Where is Boundary Value Analysis assessed?")
    expected_sources = {name for name, _ in COURSE_ITEMS}
    inv_ok = (
        sig_fwd == sig_rev
        and sources_fwd == expected_sources
        and sources_rev == expected_sources
        and any(n == "2025_Exam.md" and "B25-1" in b for n, _, b in rev_part_b_hits)
        and any(n == "Course_Handout.md" for n, _, _ in fwd_assess[:5])
        and any(n == "Course_Handout.md" for n, _, _ in rev_assess[:5])
    )
    _record(
        results,
        failures,
        "Course import-order invariance",
        inv_ok,
        f"fwd_sources={len(sources_fwd)}, rev_sources={len(sources_rev)}, edge_match={sig_fwd == sig_rev}",
    )


def run():
    results = []
    failures = []
    with tempfile.TemporaryDirectory() as folder, patch.object(folio,"DB",Path(folder)/"bench.sqlite"), patch.multiple(folio,EMBED_MODEL="",GRAPH_MODEL="",ranker=None), patch.dict(os.environ,{"ATLAS_CHAT_PROVIDER":"off"}):
        folio.init()
        for name, body in RECORDS.items():
            folio.enqueue(1,name,body.encode())
        while folio.process_one():
            pass
        client=folio.app.test_client()
        for label,query,required in CASES:
            _, hits = _ask(client, 1, query)
            top5 = [(n, b) for n, _, b in hits[:5]]
            passed=all(any(name==src and text in body for src,body in top5) for name,text in required) if required else not top5
            _record(results, failures, label, passed, ", ".join(n for n, _ in top5) or "(empty)")
        _run_course_checks(client, failures, results)
    print(f"{len(results)-len(failures)}/{len(results)} cases passed")
    return failures


if __name__=="__main__":
    raise SystemExit(bool(run()))
