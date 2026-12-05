"""10,000-passage retrieval benchmark for streaming section scan & indexed SQLite graph traversal."""

import json
import sqlite3
import tempfile
import time
import tracemalloc
from pathlib import Path

import app
import graph_engine
import rag_engine


def build_10k_fixture(db_path: Path):
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("pragma journal_mode=WAL")
    conn.execute("pragma foreign_keys=on")
    conn.executescript(
        """
        create table work(id integer primary key, name text, approved_only integer default 0, instructions text default '', rules text default '');
        create table source(id integer primary key autoincrement, w integer, name text, hash text, content blob, status text, approved integer default 1, warnings text default '[]', created integer, role text default '', year integer, coverage text default '{}', stage text default 'Ready', doc_type text default '', course_name text default '', unit_number integer, unit_title text default '', summary_tag text default '', topics_json text default '[]', md_path text default '', json_path text default '', category_hint text default '');
        create table span(id integer primary key autoincrement, s integer, loc text, body text, vec text, model text);
        create virtual table idx using fts5(title, body, tokenize='porter unicode61');
        create table link(id integer primary key, p integer, a text, rel text, b text);
        create index by_source on span(s);
        create index by_span on link(p);
        insert into work(id, name) values(1, 'Benchmark');
        """
    )
    rag_engine.ensure_rag_schema(conn)
    graph_engine.ensure_graph_schema(conn)

    # Seed 25 sources with 400 passages each = 10,000 passages (400 KB..4 MB synthetic corpus)
    span_inserts = []
    idx_inserts = []
    sid_list = []
    for c_idx, course in enumerate(("Operating Systems", "Data Structures"), start=1):
        for s_num in range(1, 13):
            doc_type = "pyq" if s_num == 12 else ("unit_ppt" if s_num <= 10 else "course_handout")
            role = "exam" if doc_type == "pyq" else ("lecture" if doc_type == "unit_ppt" else "syllabus")
            name = f"{course.split()[0]}_Source_{s_num:02d}.pdf"
            sid = conn.execute(
                "insert into source(w,name,hash,status,approved,role,year,doc_type,course_name,unit_number,unit_title) values(1,?,?,?,?,?,2026,?,?,?,?)",
                (name, f"h{c_idx}_{s_num}", "Ready", 1, role, doc_type, course, ((s_num - 1) % 4) + 1, f"Unit {((s_num - 1) % 4) + 1}"),
            ).lastrowid
            sid_list.append((sid, name, course, doc_type, ((s_num - 1) % 4) + 1))

    # Add one extra source so total is 25 sources * 400 = 10,000 passages
    extra_sid = conn.execute(
        "insert into source(w,name,hash,status,approved,role,year,doc_type,course_name,unit_number,unit_title) values(1,'DSA_May_2026_Paper.pdf','h_extra','Ready',1,'exam',2026,'pyq','Data Structures',2,'Trees and Graphs')"
    ).lastrowid
    sid_list.append((extra_sid, "DSA_May_2026_Paper.pdf", "Data Structures", "pyq", 2))

    # Build 10,000 spans (exact count = 10,000)
    span_id = 0
    for sid, name, course, doc_type, unit_num in sid_list:
        for p_idx in range(400):
            span_id += 1
            if sid == extra_sid and p_idx == 200:
                loc = "Section B"
                body = "Section B\nQ23(a): Dynamic Programming and optimal substructure proof."
            elif sid == extra_sid and p_idx == 205:
                loc = "Section C"
                body = "Section C\nQ24: Graph shortest path."
            else:
                loc = f"Page {p_idx + 1}"
                body = f"{course} Unit {unit_num} passage {p_idx + 1}: standard academic lecture content with filler tokens alpha beta gamma delta."
            span_inserts.append((sid, loc, body, doc_type, course, unit_num, '["Dynamic Programming"]' if (p_idx % 50 == 0) else "[]"))

    conn.executemany(
        "insert into span(s,loc,body,doc_type,course_name,unit_number,topics_json) values(?,?,?,?,?,?,?)",
        span_inserts,
    )
    conn.execute("insert into idx(rowid, title, body) select id, loc, body from span")

    # Populate indexed kg_node & kg_edge graph (2 courses, units, papers, Q23(a), notes)
    nodes = [
        (1, "unit:operating_systems:1", "Unit 1: Processes", "unit", "#3b82f6", 1, "Processes", "unit", None, None, "", "", '["Deadlocks"]', "", 0, "operating_systems", "unit:operating_systems:1", "", "{}"),
        (1, "unit:data_structures:1", "Unit 1: Arrays", "unit", "#3b82f6", 1, "Arrays", "unit", None, None, "", "", '["Arrays"]', "", 0, "data_structures", "unit:data_structures:1", "", "{}"),
        (1, "unit:data_structures:2", "Unit 2: Trees and Graphs", "unit", "#3b82f6", 2, "Trees and Graphs", "unit", None, None, "", "", '["Dynamic Programming"]', "", 0, "data_structures", "unit:data_structures:2", "", "{}"),
        (1, f"source:{sid_list[12][0]}", "Data_Source_Notes", "unit_ppt", "#10b981", 2, "Trees and Graphs", "unit_ppt", sid_list[12][0], 4801, "Page 1", "", '["Dynamic Programming"]', "DSA notes", 0, "data_structures", "unit:data_structures:2", "unit:data_structures:2", "{}"),
        (1, f"pyq:{extra_sid}", "DSA_May_2026_Paper.pdf", "pyq_paper", "#f59e0b", 2, "Trees and Graphs", "pyq", extra_sid, 9801, "Section B", "", '["Dynamic Programming"]', "Q23(a)", 0, "data_structures", "unit:data_structures:2", "unit:data_structures:2", "{}"),
    ]
    conn.executemany(
        "insert into kg_node(w,node_id,label,node_type,color,unit_number,unit_title,doc_type,source_id,span_id,loc,summary_tag,topics_json,preview,is_center,course_key,unit_key,parent_id,meta_json) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        nodes,
    )
    edges = [
        (1, "e1", f"pyq:{extra_sid}", "unit:data_structures:2", "tests_topic", "solid", 1.0, 9801, extra_sid, "data_structures", 0, "{}"),
        (1, "e2", f"source:{sid_list[12][0]}", "unit:data_structures:2", "in_unit", "solid", 1.0, 4801, sid_list[12][0], "data_structures", 0, "{}"),
    ]
    conn.executemany(
        "insert into kg_edge(w,edge_id,src_id,dst_id,rel,style,weight,evidence_span_id,source_id,course_key,is_inferred,meta_json) values(?,?,?,?,?,?,?,?,?,?,?,?)",
        edges,
    )
    conn.commit()
    return conn, extra_sid


def main():
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "bench10k.db"
        conn, extra_sid = build_10k_fixture(db_path)
        try:
            total = conn.execute("select count(*) from span").fetchone()[0]
            assert total == 10000, f"Expected 10000 passages, got {total}"

            # Benchmark 1: Streaming section retrieval
            tracemalloc.start()
            t0 = time.perf_counter()
            sec_spans = app._extract_section_spans(conn, [extra_sid], ["Section B"], limit=18)
            sec_ms = (time.perf_counter() - t0) * 1000.0
            _, sec_peak_bytes = tracemalloc.get_traced_memory()
            tracemalloc.stop()

            # Benchmark 2: Indexed SQLite 1-2 hop graph context retrieval
            tracemalloc.start()
            t1 = time.perf_counter()
            g_ctx = graph_engine.get_graph_context_for_rag(
                conn,
                1,
                unit_number=2,
                topics=["Dynamic Programming"],
                source_ids=[extra_sid],
                limit=6,
                query_text="Explain Q23(a) Dynamic Programming from May 2026 DSA paper",
                course_key="data_structures",
            )
            graph_ms = (time.perf_counter() - t1) * 1000.0
            _, graph_peak_bytes = tracemalloc.get_traced_memory()
            tracemalloc.stop()
        finally:
            conn.close()

        print(
            json.dumps(
                {
                    "passages": total,
                    "section_hits": len(sec_spans),
                    "section_ms": round(sec_ms, 2),
                    "section_peak_kb": round(sec_peak_bytes / 1024.0, 2),
                    "graph_hits": len(g_ctx),
                    "graph_ms": round(graph_ms, 2),
                    "graph_peak_kb": round(graph_peak_bytes / 1024.0, 2),
                },
                indent=2,
            )
        )
        assert len(sec_spans) == 5, f"Expected 5 spans in Section B, got {len(sec_spans)}"
        assert sec_peak_bytes < 5 * 1024 * 1024, f"Section peak memory too high: {sec_peak_bytes}"
        assert graph_peak_bytes < 5 * 1024 * 1024, f"Graph peak memory too high: {graph_peak_bytes}"
        assert sec_ms < 500.0 and graph_ms < 500.0, f"Latency exceeded target: sec={sec_ms}, graph={graph_ms}"

        quality = run_academic_quality_benchmark()
        print(json.dumps(quality, indent=2))
        assert quality["synonym_recall_at_5"] >= 0.75, f"Synonym recall below threshold: {quality}"
        assert quality["correct_page_accuracy"] >= 0.75, f"Page accuracy below threshold: {quality}"
        assert quality["citation_support_rate"] >= 0.75, f"Citation support below threshold: {quality}"


def run_academic_quality_benchmark():
    """Measure synonym recall, exact-page accuracy, and citation support on realistic multi-page course papers."""
    with tempfile.TemporaryDirectory() as tmp:
        conn = sqlite3.connect(str(Path(tmp) / "quality.db"))
        conn.row_factory = sqlite3.Row
        conn.execute("pragma foreign_keys=on")
        conn.executescript(
            """
            create table work(id integer primary key, name text, approved_only integer default 0);
            create table source(id integer primary key autoincrement, w integer, name text, hash text, content blob, status text, approved integer default 1, warnings text default '[]', created integer, role text default '', year integer, coverage text default '{}', stage text default 'Ready', doc_type text default '', course_name text default '', unit_number integer, unit_title text default '', summary_tag text default '', topics_json text default '[]', md_path text default '', json_path text default '');
            create table span(id integer primary key autoincrement, s integer, loc text, body text, vec text, model text);
            create virtual table idx using fts5(title, body, tokenize='porter unicode61');
            create table link(id integer primary key, p integer, a text, rel text, b text);
            insert into work(id, name) values(1, 'Quality Bench');
            """
        )
        rag_engine.ensure_rag_schema(conn)
        graph_engine.ensure_graph_schema(conn)
        try:
            docs = [
                (
                    "OS_Memory_Lectures.pdf",
                    "lecture",
                    2026,
                    "unit_ppt",
                    "Operating Systems",
                    2,
                    "Memory Management",
                    [
                        ("Page 1", 1, "Overview of virtual address spaces and segmentation tables."),
                        ("Page 2", 2, "TLB hardware caching and hierarchical page table walks."),
                        ("Page 3", 3, "Working set model: excessive page fault activity degrades CPU utilization when resident sets thrash."),
                        ("Page 4", 4, "Belady anomaly happens in FIFO replacement unlike LRU stack algorithms."),
                    ],
                ),
                (
                    "OS_Concurrency_Notes.pdf",
                    "lecture",
                    2026,
                    "unit_ppt",
                    "Operating Systems",
                    1,
                    "Synchronization",
                    [
                        ("Page 1", 1, "Peterson solution and semaphore atomic wait/signal primitives."),
                        ("Page 2", 2, "Critical section guarantees using mutex locks prevent race conditions."),
                        ("Page 3", 3, "Coffman four conditions including circular wait cause permanent resource block."),
                    ],
                ),
                (
                    "DSA_Algorithms_Handout.pdf",
                    "syllabus",
                    2026,
                    "unit_ppt",
                    "Data Structures",
                    3,
                    "Algorithm Design",
                    [
                        ("Page 1", 1, "Asymptotic upper bound analysis shows mergesort takes O(n log n) in worst case."),
                        ("Page 2", 2, "Top down memoization and optimal substructure solve overlapping subproblems cleanly."),
                        ("Page 3", 3, "Balanced AVL binary search tree maintains O(log n) height invariants."),
                    ],
                ),
            ]
            for name, role, year, doc_type, course, unit_num, unit_title, pages in docs:
                sid = conn.execute(
                    "insert into source(w,name,hash,status,approved,role,year,doc_type,course_name,unit_number,unit_title) values(1,?,?,?,?,?,?,?,?,?,?)",
                    (name, f"qh_{name}", "Ready", 1, role, year, doc_type, course, unit_num, unit_title),
                ).lastrowid
                for loc, pnum, body in pages:
                    pid = conn.execute(
                        "insert into span(s,loc,body,doc_type,course_name,unit_number,unit_title,page_num) values(?,?,?,?,?,?,?,?)",
                        (sid, loc, body, doc_type, course, unit_num, unit_title, pnum),
                    ).lastrowid
                    conn.execute("insert into idx(rowid,title,body) values(?,?,?)", (pid, loc, body))
            conn.commit()
            graph_engine.rebuild_academic_graph(conn, 1)

            cases = [
                # (query_with_synonyms, expected_source, expected_page_num)
                ("What causes paging thrashing?", "OS_Memory_Lectures.pdf", 3),
                ("Explain mutual exclusion in concurrent code", "OS_Concurrency_Notes.pdf", 2),
                ("Explain deadlock four conditions", "OS_Concurrency_Notes.pdf", 3),
                ("What is Big-O runtime of mergesort?", "DSA_Algorithms_Handout.pdf", 1),
                ("How does dynamic programming handle subproblems?", "DSA_Algorithms_Handout.pdf", 2),
                ("How does BST height stay balanced?", "DSA_Algorithms_Handout.pdf", 3),
            ]
            synonym_hits = 0
            page_hits = 0
            citation_supported = 0
            for query, exp_src, exp_page in cases:
                res = rag_engine.hybrid_retrieve(conn, 1, query, limit=5)
                refs = res["refs"]
                matched_src = any(r["name"] == exp_src for r in refs)
                matched_page = any(r["name"] == exp_src and r.get("page_num") == exp_page for r in refs)
                if matched_src:
                    synonym_hits += 1
                if matched_page:
                    page_hits += 1
                if refs and refs[0]["name"] == exp_src and refs[0].get("page_num") == exp_page:
                    citation_supported += 1

            total = len(cases)
            return {
                "quality_cases": total,
                "synonym_recall_at_5": round(synonym_hits / total, 4),
                "correct_page_accuracy": round(page_hits / total, 4),
                "citation_support_rate": round(citation_supported / total, 4),
            }
        finally:
            conn.close()


if __name__ == "__main__":
    main()
