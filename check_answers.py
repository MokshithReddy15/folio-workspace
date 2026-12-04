"""Exercise the actual chat route with synthetic evidence in a disposable database."""
import json
import re
import tempfile
from pathlib import Path

import app as folio
import chat_provider


def run():
    provider, _ = chat_provider.configuration()
    if provider == "off":
        raise ValueError("Configure a chat provider before running this check.")
    original = folio.DB
    with tempfile.TemporaryDirectory() as tmp:
        try:
            folio.DB = Path(tmp) / "evaluation.sqlite"
            folio.init()
            client = folio.app.test_client()
            headers = {"X-Workspace-Request":"1"}
            client.post("/api/w/1/example", headers=headers)
            while folio.process_one():
                pass
            for complete in (True, False):
                result = client.post("/api/w/1/chat",headers=headers,json={
                    "question":"Who supplied the replacement bearing for pump P7 and what was its lot? Cite the record for each fact. Say if the supplier is unknown."
                })
                if result.status_code != 200:
                    raise ValueError(f"Chat endpoint returned {result.status_code}")
                message = result.get_json()
                if message["mode"] not in ("OpenAI","OpenRouter","Local AI"):
                    raise ValueError(message["mode"])
                refs = json.loads(message["refs"])
                answer = message["answer"].lower()
                cited = {refs[int(x)-1]["name"] for x in re.findall(r"\[(\d+)\]",answer)}
                required = {"Maintenance log.md"}
                if complete:
                    required.add("Purchasing ledger.csv")
                if "l-204" not in answer or ("northline supply" in answer) != complete or not required <= cited:
                    raise ValueError("Answer failed the supplier, lot or source citation check.")
                if not complete and not re.search(r"unknown|unavailable|unspecified|cannot|could not|not (?:identify|identified|available|recorded|given|provided|mentioned|listed|specified|stated|documented|found|disclosed)|no (?:supplier|evidence|record)",answer):
                    raise ValueError("Answer did not acknowledge the missing supplier.")
                print(message["mode"],message["answer"])
                if complete:
                    ledger=next(r for r in refs if r["name"]=="Purchasing ledger.csv")
                    if client.delete(f"/api/w/1/source/{ledger['s']}",headers=headers).status_code!=200:
                        raise ValueError("Failed to remove the synthetic ledger")
        finally:
            folio.DB = original


if __name__=="__main__":
    try:
        run()
    except ValueError as exc:
        raise SystemExit(str(exc))
