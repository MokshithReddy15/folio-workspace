"""Upload synthetic fixtures and evaluate 30 independent questions on Folio's HTTP routes."""
import argparse
from collections import Counter
import getpass
import io
import json
import os
import re
import tempfile
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import app


# Domain, project, identifier, assigned team, period, target, actual.
FIXTURES = [
    ("maintenance","Juniper Pump","MX-184","Ochre Works","Q1",72,67),
    ("education","Cobalt Seminar","ED-752","Lime Faculty","Q2",48,54),
    ("research","Violet Trial","RS-319","Ivory Lab","Q3",86,81),
    ("accounts","Copper Ledger","FN-426","Slate Group","Q4",93,102),
    ("software","Silver Compiler","SW-583","Coral Systems","Q2",37,41),
]


CITATION = re.compile(r"\[([0-9]+)\]")
_GUESS_MARKERS = re.compile(
    r"\b(?:maybe|perhaps|possibly|probably|likely|presumably|guess|i think|"
    r"might be|could be|would be|appears to be|seems to be)\b"
)
_ABSENCE_MARKERS = re.compile(
    r"\b(?:"
    r"unknown|"
    r"missing|absent|unavailable|unspecified|"
    r"not\s+(?:mentioned|stated|specified|indicated|recorded|provided|listed|found|"
    r"available|present|disclosed|given|included|known|determined)|"
    r"(?:do|does|did)\s+not\s+(?:mention|state|specify|indicate|say|contain|include|"
    r"record|identify|provide|show|disclose)|"
    r"(?:cannot|could\s+not|unable\s+to)\s+(?:determine|tell|identify|verify|find|confirm|answer)|"
    r"no\s+(?:mention|record|information|evidence|data|details)|"
    r"insufficient\s+(?:evidence|information|details)"
    r")\b"
)


def is_abstention(content):
    """Accept UNKNOWN or an unhedged explanatory abstention noting missing facts."""
    low = " ".join(content.split()).casefold()
    if not low:
        return False
    if re.fullmatch(r"unknown[.!]*", low):
        return True
    if re.match(r"^unknown\b[\s:;,.\-—–]*(?:but|however|though|although)\b", low):
        return False
    if _GUESS_MARKERS.search(low):
        return False
    if not _ABSENCE_MARKERS.search(low):
        return False
    sentences = [s.strip() for s in re.split(r"(?<=[.!?\n])\s+|;\s+", low) if s.strip()]
    if len(sentences) > 1 and re.fullmatch(r"unknown[.!]*", sentences[0]):
        return all(_ABSENCE_MARKERS.search(s) for s in sentences[1:])
    return True


def score_answer(answer, fact, expected, refs, allowed=None):
    """Grade the requested short answer separately from citation coverage."""
    numbers = [int(token) for token in CITATION.findall(answer)]
    valid = all(1 <= number <= len(refs) for number in numbers)
    cited = {refs[number - 1]["name"] for number in numbers if 1 <= number <= len(refs)}
    content = " ".join(CITATION.sub("", answer).split()).rstrip(".").strip()
    if fact is None:
        value_match = is_abstention(content)
        domain_docs = set(allowed) if allowed is not None else set(expected)
        citations_match = valid and (not domain_docs or cited.issubset(domain_docs))
    else:
        value_match = content.casefold() == fact.casefold()
        if re.fullmatch(r"-?\d+", fact):
            numeric = content.replace("\u2212", "-")
            if re.fullmatch(r"[+-]?\d+(?:\.\d+)?", numeric):
                value_match = Decimal(numeric) == Decimal(fact)
        citations_match = valid and set(expected).issubset(cited)
    return dict(value_match=value_match, citations_match=citations_match,
                cited_sources=sorted(cited), answer_match=value_match and citations_match)


def summarize(results):
    answerable = [row for row in results if row["complete"] is not None]
    generated = [row for row in results if row["answer_match"] is not None]
    return {
        "questions": len(results),
        "retrieval_eligible": len(answerable),
        "all_required_sources_in_top5": sum(row["complete"] for row in answerable),
        "model_answers_returned": len(generated),
        "exact_value_and_citations_passed": sum(row["answer_match"] for row in generated),
        "exact_value_and_citations_rate_among_generated": (
            sum(row["answer_match"] for row in generated) / len(generated) if generated else None
        ),
        "modes": dict(Counter(row["mode"] for row in results)),
    }


def evaluate(folder, provider_status):
    client=app.app.test_client()
    headers={"X-Workspace-Request":"1"}
    style = ("Give only the requested identifier, period, team name or signed numeric value, "
             "followed by bracketed citations for every document used. For absent information "
             "answer only UNKNOWN. Omit explanation and units.")
    settings = client.post("/api/w/1/settings", headers=headers, json={"instructions": style})
    if settings.status_code != 200:
        raise RuntimeError("Could not set the benchmark answer format")
    cases=[]
    def upload(name,body):
        (folder/name).write_text(body,encoding="utf-8")
        reply=client.post("/api/w/1/sources",headers=headers,data={"files":(io.BytesIO(body.encode()),name)})
        if reply.status_code!=202: raise RuntimeError(f"Upload failed: {name}")
    for domain,project,code,team,period,target,actual in FIXTURES:
        brief=domain+"-brief.md"
        table=domain+"-register.csv"
        upload(brief,f"# {project}\nThe internal reference for {project} is {code}. The reporting period is {period}.")
        upload(table,f"Reference,Assigned team,Target units,Actual units\n{code},{team},{target},{actual}\n")
        cases.extend([
            (domain,"identifier",f"What is the internal reference for {project}?",[brief],code),
            (domain,"period",f"What is the reporting period for {project}?",[brief],period),
            (domain,"target",f"What is the target for {code} in units?",[table],str(target)),
            (domain,"join",f"Which team is assigned to {project}?",[brief,table],team),
            (domain,"calculation",f"For {code}, what is actual units minus target units?",[table],str(actual-target)),
            (domain,"missing",f"Who approved the budget for {project}?",[],None),
        ])
    while app.process_one(): pass
    sources=client.get("/api/w/1/sources").get_json()
    if len(sources)!=10 or any(s["status"]!="Ready" for s in sources): raise RuntimeError("Incomplete import")
    results=[]
    for domain,kind,q,expected,fact in cases:
        question=q+" If the requested fact is absent, say UNKNOWN."
        response=client.post("/api/w/1/chat",headers=headers,json={"question":question})
        if response.status_code!=200: raise RuntimeError(f"Chat returned {response.status_code}")
        message=response.get_json()
        refs=json.loads(message["refs"])
        hits=[r["name"] for r in refs[:5]]
        for r in refs:
            evidence=client.get(f"/api/w/1/evidence/{r['id']}")
            if evidence.status_code!=200 or not evidence.json["body"]: raise RuntimeError("Broken citation")
        retrieval=set(expected)<=set(hits) if expected else None
        generated=message["mode"] in {"OpenAI", "OpenRouter", "Local AI"}
        answer=message["answer"]
        domain_docs = [domain + "-brief.md", domain + "-register.csv"]
        required_citations = expected
        allowed_citations = domain_docs if fact is None else None
        grading = score_answer(answer, fact, required_citations, refs, allowed=allowed_citations) if generated else {
            "value_match": None, "citations_match": None, "cited_sources": [], "answer_match": None
        }
        results.append(dict(domain=domain,kind=kind,question=q,expected_answer=fact,expected_sources=expected,required_citations=required_citations,allowed_citations=allowed_citations,top5=hits,complete=retrieval,mode=message["mode"],answer=answer,**grading))
    (folder/"results.json").write_text(json.dumps(results,indent=2,ensure_ascii=False),encoding="utf-8")
    summary = summarize(results)
    summary["provider_check"] = provider_status
    summary["by_kind"] = {kind: summarize([r for r in results if r["kind"] == kind])
                          for kind in sorted({r["kind"] for r in results})}
    summary["grading"] = "Exact short answer or unhedged abstention with required/domain source citations on synthetic documents."
    (folder/"summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    for kind, scores in summary["by_kind"].items():
        eligible = scores["retrieval_eligible"]
        coverage = f"{scores['all_required_sources_in_top5']}/{eligible}" if eligible else "n/a"
        print(f"{kind}: complete evidence {coverage}, generated {scores['model_answers_returned']}")
    print("Model answers returned:", summary["model_answers_returned"], "/", len(results))
    if summary["model_answers_returned"]:
        print("Exact answer and citation passes:", summary["exact_value_and_citations_passed"],
              "/", summary["model_answers_returned"])
    return summary


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    provider = parser.add_mutually_exclusive_group()
    provider.add_argument("--live-free",action="store_true",help="Use the free OpenRouter route")
    provider.add_argument("--local",action="store_true",help="Use local Ollama with Qwen")
    parser.add_argument("--model",help="Override the model for --local or specify a :free OpenRouter model")
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    if args.model and not (args.live_free or args.local):
        parser.error("--model needs --local or --live-free")
    if args.model and args.live_free and not (args.model == "openrouter/free" or args.model.endswith(":free")):
        parser.error("--live-free requires openrouter/free or a :free model")
    name = "openrouter" if args.live_free else "ollama" if args.local else "off"
    env={"ATLAS_CHAT_PROVIDER":name, "ATLAS_CHAT_MODEL": args.model or ""}
    if args.live_free and not os.getenv("OPENROUTER_API_KEY"):
        env["OPENROUTER_API_KEY"]=getpass.getpass("OpenRouter key: ")
    with tempfile.TemporaryDirectory() as tmp, patch.object(app,"DB",Path(tmp)/"eval.sqlite"), patch.multiple(app,EMBED_MODEL="",GRAPH_MODEL="",ranker=None), patch.dict(os.environ,env):
        app.init()
        status = {"provider": name, "model": None, "ready": None}
        if name != "off":
            status = app.chat_provider.check()
            if not status["ready"]:
                print("Generation unavailable:", status["reason"], "Continuing retrieval checks.")
                os.environ["ATLAS_CHAT_PROVIDER"] = "off"
        summary = evaluate(args.output,status)
        if name != "off" and summary["model_answers_returned"] < summary["questions"]:
            raise SystemExit(2)
