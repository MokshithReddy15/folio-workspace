"""Evidence-preserving enumeration of numbered exam questions."""
import re


PART = re.compile(r"\b(?:part|section)\s*[-–—:]?\s*([a-f])\b", re.I)
HEADER = re.compile(r"^\s*(?:#{1,4}\s*)?(?:part|section)\s*[-–—:]?\s*([a-f])\b(?:\s*[-–—:.(\[]?\s*(.*))?$", re.I)
ITEM = re.compile(r"^\s*(?:q(?:uestion)?\.?\s*)?(\d{1,3})(?:\s*([a-h])[.)]|\(([a-h])\)[.:]?|[.)\]:-])\s*(.*)$", re.I)
YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
NOISE = re.compile(r"^(?:page\s+\d+(?:\s+(?:of|/)\s*\d+)?|p\.?t\.?o\.?|turn over|end of (?:the )?(?:paper|examination))\.?$", re.I)


def listing_request(question):
    part = PART.search(question)
    if not part:
        return None
    stripped = re.sub(r"^(?:(?:hi|hello|hey|please|could you|can you)[\s,!.-]+)+", "", question.strip(), flags=re.I)
    if not re.search(r"\b(?:questions?|qns?|ques)\b", stripped, re.I):
        return None
    if re.search(r"\b(?:compare|solve|explain|answer|answers|predict|important|repeated|frequent|hardest|easiest|difficult|summari[sz]e|how many)\b", stripped, re.I):
        return None
    if re.search(r"\bquestion\s*\d", stripped, re.I):
        return None
    parts = {m[1].upper() for m in PART.finditer(stripped)}
    years = set(YEAR.findall(stripped))
    return parts, years


def section_lines(rows):
    """Yield each line and its contributing passages, removing the index chunk overlap."""
    last = None
    buffer = ""
    ranges = []
    def lines():
        start = 0
        for line in buffer.splitlines(keepends=True):
            end = start + len(line)
            refs = [r for left, right, r in ranges if left < end and right > start]
            yield line.strip(), refs
            start = end

    for row in rows:
        text = row["body"]
        if row["loc"] != last:
            yield from lines()
            buffer, ranges = "", []
            last = row["loc"]
        if buffer:
            overlap = next((n for n in range(min(512, len(buffer), len(text)), 23, -1)
                            if buffer.endswith(text[:n])), 0)
            if overlap:
                text = text[overlap:]
            else:
                buffer += "\n"
        start = len(buffer)
        buffer += text
        ranges.append((start, len(buffer), row))
    yield from lines()


def enumerate_paper(rows, part, warnings):
    active = False
    found = False
    closed = False
    items = []
    expected_count = None
    for line, refs in section_lines(rows):
        header = HEADER.match(line)
        if header:
            if active and header[1].upper() != part:
                closed = True
                break
            active = header[1].upper() == part
            found |= active
            if active:
                count = re.search(r"\b(\d{1,2})\s+questions\b", header[2] or "", re.I)
                if count:
                    expected_count = int(count[1])
            continue
        if not active or not line or NOISE.fullmatch(line):
            continue
        match = ITEM.match(line)
        if match and items and int(match[1]) < items[-1][0] and (not match[4].strip() or re.match(r"^[ivx]+[.)]\s", match[4], re.I)):
            match = None
        if match:
            items.append((int(match[1]), [line], list(refs)))
        elif items:
            items[-1][1].append(line)
            items[-1][2].extend(refs)
    if not found or not items:
        return f"I could not identify numbered Part {part} questions in this paper.", []
    passages, indexes, answer = [], {}, []
    for _, lines, refs in items:
        citations = []
        for ref in refs:
            pid = ref["id"]
            if pid not in indexes:
                passages.append(dict(ref))
                indexes[pid] = len(passages)
            if indexes[pid] not in citations:
                citations.append(indexes[pid])
        answer.append(" ".join(lines) + " " + " ".join(f"[{index}]" for index in citations))
    numbers = [item[0] for item in items]
    incomplete = (any(right not in (left, left + 1) for left, right in zip(numbers, numbers[1:]))
                  or bool(expected_count and len(set(numbers)) != expected_count)
                  or bool(re.search(r"no readable text|OCR unavailable|extraction failed|rendering unavailable", warnings, re.I)))
    heading = f"Part {part} questions in {passages[0]['name']}"
    if incomplete:
        heading += "\nCoverage may be incomplete. Check the numbered questions against the original paper."
    elif not closed:
        heading += "\nThe indexed text ends in this section. Check the final page for continuation."
    return heading + "\n\n" + "\n\n".join(answer), passages


def list_section(c, w, policy, q, scope):
    from app import FIELDS, JOIN, SCOPE
    requested = listing_request(q)
    if requested is None or (scope and set(scope) != {"source_id"}):
        return None
    parts, years = requested
    if len(parts) != 1 or len(years) > 1:
        return "Choose one paper and one section to list.", []
    where = SCOPE
    params = [w, policy]
    if scope:
        where += " and s.id=?"
        params.append(scope["source_id"])
    papers = []
    months = r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b"
    wanted_months = set(re.findall(months, q.casefold()))
    for paper in c.execute("select s.id,s.name,s.role,s.year,s.doc_type,s.warnings from source s where " + where +
                           " order by s.name,s.id", params):
        name = paper["name"].lower().replace("_", " ")
        if not scope and paper["role"] != "exam" and "pyq" not in str(paper["doc_type"]).lower() and not re.search("pyq|exam|paper", name):
            continue
        paper_years = {str(paper["year"])} if paper["year"] else set(YEAR.findall(name))
        if years and not years.intersection(paper_years):
            continue
        if wanted_months and not wanted_months.intersection(re.findall(months, name)):
            continue
        papers.append(paper)
    exact = [paper for paper in papers if paper["name"].casefold() in q.casefold()]
    papers = exact or papers
    if not papers:
        return "No searchable paper matches that selection. Check the source name, year and approval.", []
    if len(papers) > 1:
        return "Which paper should I use? " + ", ".join(row["name"] for row in papers[:12]), []
    paper = papers[0]
    rows = c.execute("select " + FIELDS + JOIN + "where p.s=? order by p.id", (paper["id"],))
    try:
        return enumerate_paper(rows, next(iter(parts)), paper["warnings"] or "")
    finally:
        rows.close()
