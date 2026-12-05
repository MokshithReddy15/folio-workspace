import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import graph_engine


def _init_minimal_db(db_path):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("pragma foreign_keys=on")
    conn.executescript(
        """
        create table work(id integer primary key, name text not null, approved_only integer default 0);
        create table source(
            id integer primary key autoincrement,
            w integer references work(id),
            name text,
            hash text,
            content blob,
            status text,
            approved integer default 0,
            warnings text default '[]',
            created integer,
            role text not null default '',
            year integer,
            coverage text not null default '{}',
            md_path text not null default '',
            json_path text not null default ''
        );
        create table span(
            id integer primary key autoincrement,
            s integer references source(id) on delete cascade,
            loc text,
            body text,
            vec text,
            model text,
            doc_type text not null default '',
            unit_number integer,
            unit_title text not null default '',
            topics_json text not null default '[]',
            summary_tag text not null default ''
        );
        create table link(
            id integer primary key,
            p integer references span(id) on delete cascade,
            a text,
            rel text,
            b text
        );
        insert into work(id, name) values(1, 'Course Workspace');
        """
    )
    graph_engine.ensure_graph_schema(conn)
    return conn


def _add_source(
    conn,
    *,
    w=1,
    name,
    spans,
    role="",
    year=None,
    approved=1,
    json_path="",
    links=None,
):
    sid = conn.execute(
        "insert into source(w,name,hash,content,status,approved,role,year,json_path) "
        "values(?,?,?,?, 'Ready', ?,?,?,?)",
        (w, name, f"h_{name}_{w}", b"content", approved, role, year, json_path),
    ).lastrowid
    span_ids = []
    for sp in spans:
        pid = conn.execute(
            "insert into span(s,loc,body,doc_type,unit_number,unit_title,topics_json,summary_tag) "
            "values(?,?,?,?,?,?,?,?)",
            (
                sid,
                sp.get("loc", "Page 1"),
                sp["body"],
                sp.get("doc_type", ""),
                sp.get("unit_number"),
                sp.get("unit_title", ""),
                json.dumps(sp.get("topics", [])),
                sp.get("summary_tag", ""),
            ),
        ).lastrowid
        span_ids.append(pid)
    if links and span_ids:
        for a, rel, b in links:
            conn.execute(
                "insert into link(p,a,rel,b) values(?,?,?,?)",
                (span_ids[0], a, rel, b),
            )
    return sid, span_ids


class AcademicGraphTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db_path = Path(self.temp.name) / "academic.sqlite"
        self.conn = _init_minimal_db(self.db_path)
        self.addCleanup(self.conn.close)

    def _populate_full_course(self, conn=None, order=None):
        c = conn or self.conn
        docs = {
            "handout": dict(
                name="Course_Handout.md",
                role="syllabus",
                spans=[
                    {
                        "loc": "Course Handout / Lines 1-10",
                        "doc_type": "course_handout",
                        "body": (
                            "# CS201 Data Structures and Algorithms\n"
                            "## Unit 1: Trees & Balanced Search Structures\n"
                            "Topics: AVL Tree, Rotations, Binary Search Tree, B-Tree\n"
                            "## Unit 2: Graph Algorithms\n"
                            "Topics: BFS, DFS, Dijkstra, Minimum Spanning Tree\n"
                            "## Unit 3: Dynamic Programming\n"
                            "Topics: Knapsack, Longest Common Subsequence, Memoization\n"
                        ),
                    }
                ],
                links=[("CS201", "Reviewed: prerequisite", "Discrete Math")],
            ),
            "ppt1": dict(
                name="Unit1_Slides.pptx",
                role="lecture",
                spans=[
                    {
                        "loc": "Slide 1",
                        "doc_type": "unit_ppt",
                        "unit_number": 1,
                        "topics": ["AVL Tree", "Rotations"],
                        "body": "AVL Tree balancing uses LL, RR, LR, and RL rotations to keep height O(log n).",
                    },
                    {
                        "loc": "Slide 2",
                        "doc_type": "unit_ppt",
                        "unit_number": 1,
                        "topics": ["B-Tree"],
                        "body": "B-Tree nodes store multiple sorted keys for disk-friendly indexing.",
                    },
                ],
            ),
            "ppt2": dict(
                name="Unit2_Notes.pdf",
                role="lecture",
                spans=[
                    {
                        "loc": "Page 1",
                        "doc_type": "unit_ppt",
                        "unit_number": 2,
                        "topics": ["Dijkstra", "BFS"],
                        "body": "Dijkstra computes shortest paths in graphs with non-negative edge weights.",
                    }
                ],
            ),
            "practice1": dict(
                name="Unit1_Practice.md",
                role="tutorial",
                spans=[
                    {
                        "loc": "Unit 1 Practice / Lines 1-6",
                        "doc_type": "practice_question",
                        "unit_number": 1,
                        "body": (
                            "Q1. Insert 10, 20, 30 into an AVL Tree and show the LL rotation.\n"
                            "Topics: AVL Tree, Rotations\n"
                            "Q2. Compare Binary Search Tree worst-case height with AVL Tree.\n"
                            "Topics: Binary Search Tree, AVL Tree\n"
                        ),
                    }
                ],
            ),
            "pyq2025": dict(
                name="PYQ_2025.pdf",
                role="exam",
                year=2025,
                spans=[
                    {
                        "loc": "Page 1",
                        "doc_type": "pyq",
                        "body": (
                            "End Semester Examination 2025\n"
                            "Q1 (10 marks): Explain AVL Tree rotations when inserting keys 30, 20, 10.\n"
                            "Q2 (15 marks): Trace Dijkstra shortest path from vertex S on the given weighted graph.\n"
                        ),
                    }
                ],
            ),
            "pyq2024": dict(
                name="PYQ_2024.pdf",
                role="exam",
                year=2024,
                spans=[
                    {
                        "loc": "Page 1",
                        "doc_type": "pyq",
                        "body": (
                            "End Semester Examination 2024\n"
                            "Q1 (12 marks): Apply Dijkstra algorithm and compare with BFS on unweighted graphs.\n"
                            "Q2 (10 marks): Solve 0/1 Knapsack using Dynamic Programming memoization table.\n"
                        ),
                    }
                ],
            ),
        }
        ids = {}
        for key in (order or ["handout", "ppt1", "ppt2", "practice1", "pyq2025", "pyq2024"]):
            ids[key] = _add_source(c, **docs[key])
        return ids

    def test_hierarchy_colors_standard_vs_fallback_and_cross_links(self):
        self._populate_full_course()
        res = graph_engine.rebuild_academic_graph(self.conn, 1)
        payload = graph_engine.get_graph_payload(self.conn, 1)

        nodes_by_id = {n["node_id"]: n for n in payload["nodes"]}
        edges = payload["edges"]

        # Verify Center Course Handout + 3 Unit branches + exact colors
        centers = [n for n in payload["nodes"] if n["is_center"]]
        self.assertEqual(len(centers), 1)
        self.assertEqual(centers[0]["node_type"], "course_handout")
        self.assertEqual(centers[0]["color"], "#f59e0b")

        units = {n["unit_number"]: n for n in payload["nodes"] if n["node_type"] == "unit"}
        self.assertEqual(set(units.keys()), {1, 2, 3})
        for u in units.values():
            self.assertEqual(u["color"], "#3b82f6")

        color_expectations = {
            "unit_ppt": "#10b981",
            "practice_set": "#06b6d4",
            "practice_question": "#14b8a6",
            "pyq_paper": "#a855f7",
            "pyq_question": "#ec4899",
        }
        for ntype, expected_color in color_expectations.items():
            matching = [n for n in payload["nodes"] if n["node_type"] == ntype]
            self.assertTrue(matching, f"Expected nodes of type {ntype}")
            for node in matching:
                self.assertEqual(node["color"], expected_color)

        # Unit 1 Standard Path: Course Unit 1 -> Unit1_Slides.pptx -> Unit1_Practice.md -> PQ -> PYQ_2025.pdf -> PYQ Q1
        self.assertTrue(
            any(
                e["rel"] == "has_unit"
                and e["a_type"] == "course_handout"
                and e["b_type"] == "unit"
                and e["b_id"].startswith("unit:")
                and e["b_id"].endswith(":1")
                for e in edges
            )
        )
        self.assertTrue(
            any(
                e["rel"] == "taught_in"
                and e["a_type"] == "unit"
                and e["a_id"].startswith("unit:")
                and e["a_id"].endswith(":1")
                and e["b"] == "Unit1_Slides.pptx"
                for e in edges
            )
        )
        self.assertTrue(
            any(
                e["rel"] == "practiced_in"
                and e["a"] == "Unit1_Slides.pptx"
                and e["b"] == "Unit1_Practice.md"
                and e["style"] == "solid"
                for e in edges
            )
        )
        self.assertTrue(
            any(
                e["rel"] == "contains_question"
                and e["a"] == "Unit1_Practice.md"
                and e["b_type"] == "practice_question"
                for e in edges
            )
        )
        self.assertTrue(
            any(
                e["rel"] == "prepares_for"
                and e["a_type"] == "practice_question"
                and e["b"] == "PYQ_2025.pdf"
                and e["unit_number"] == 1
                for e in edges
            )
        )
        self.assertFalse(
            any(e["rel"] == "direct_pyq_fallback" and e["unit_number"] == 1 for e in edges)
        )

        # Unit 2 Fallback Path (PPT present, no Practice Questions): Unit2_Notes.pdf -> direct_pyq_fallback -> PYQ Papers
        self.assertTrue(
            any(
                e["rel"] == "direct_pyq_fallback"
                and e["a"] == "Unit2_Notes.pdf"
                and e["b"] == "PYQ_2025.pdf"
                and e["style"] == "solid"
                and e["unit_number"] == 2
                for e in edges
            )
        )
        # Unit 3 Fallback Path (no PPT, no Practice Questions): Course Unit 3 -> direct_pyq_fallback -> PYQ_2024.pdf
        self.assertTrue(
            any(
                e["rel"] == "direct_pyq_fallback"
                and e["a_type"] == "unit"
                and e["a_id"].startswith("unit:")
                and e["a_id"].endswith(":3")
                and e["b"] == "PYQ_2024.pdf"
                and e["unit_number"] == 3
                for e in edges
            )
        )

        # Stats
        self.assertEqual(res["stats"]["unit_count"], 3)
        self.assertEqual(payload["stats"]["fallback_units"], [2, 3])
        self.assertEqual(payload["stats"]["standard_units"], [1])
        self.assertEqual(payload["stats"]["pending_count"], 0)
        self.assertGreaterEqual(payload["stats"]["cross_link_count"], 2)

        # Dashed cross-links: Practice Q1 <-> PYQ_2025 Q1 (AVL Tree) & PYQ_2024 Q1 <-> PYQ_2025 Q2 (Dijkstra)
        dashed = [e for e in edges if e["rel"] == "shares_topic"]
        self.assertTrue(dashed)
        for d in dashed:
            self.assertEqual(d["style"], "dashed")
            self.assertTrue(d["shared_topics"])
        self.assertTrue(
            any(
                d["a_type"] == "practice_question"
                and d["b_type"] == "pyq_question"
                and any("avl" in t.casefold() for t in d["shared_topics"])
                for d in dashed
            )
        )
        self.assertTrue(
            any(
                d["a_type"] == "pyq_question"
                and d["b_type"] == "pyq_question"
                and any("dijkstra" in t.casefold() for t in d["shared_topics"])
                for d in dashed
            )
        )

        # Reviewed link preserved
        self.assertTrue(
            any(
                e["a"] == "CS201" and e["rel"] == "Reviewed: prerequisite" and e["b"] == "Discrete Math"
                for e in edges
            )
        )
        # Unit 1 filter excludes Unit 2 & Unit 3 questions
        u1_payload = graph_engine.get_graph_payload(self.conn, 1, unit=1)
        self.assertTrue(any(e["rel"] == "prepares_for" for e in u1_payload["edges"]))
        self.assertFalse(any(e["rel"] == "direct_pyq_fallback" for e in u1_payload["edges"]))
        self.assertTrue(all(n["unit_number"] in (None, 1) for n in u1_payload["nodes"]))
        self.assertIn("course_handout", {n["node_type"] for n in u1_payload["nodes"]})
        self.assertTrue(nodes_by_id)

    def test_out_of_order_upload_and_dynamic_path_transition(self):
        # 1. Upload PYQ and Unit 2 Notes BEFORE Course Handout exists
        _add_source(
            self.conn,
            name="PYQ_2025.pdf",
            role="exam",
            year=2025,
            spans=[
                {
                    "loc": "Page 1",
                    "doc_type": "pyq",
                    "body": (
                        "Q1: Explain AVL Tree rotations.\n"
                        "Q2: Trace Dijkstra shortest path algorithm.\n"
                    ),
                }
            ],
        )
        _add_source(
            self.conn,
            name="Unit2_Notes.pdf",
            role="lecture",
            spans=[
                {
                    "loc": "Page 1",
                    "doc_type": "unit_ppt",
                    "unit_number": 2,
                    "topics": ["Dijkstra"],
                    "body": "Dijkstra shortest path notes.",
                }
            ],
        )
        graph_engine.rebuild_academic_graph(self.conn, 1)
        pending_payload = graph_engine.get_graph_payload(self.conn, 1)

        pending_nodes = [n for n in pending_payload["nodes"] if n["node_type"] == "pending_cluster"]
        self.assertEqual(len(pending_nodes), 1)
        self.assertEqual(pending_nodes[0]["label"], "Unassigned / Pending Syllabus")
        self.assertEqual(pending_nodes[0]["color"], "#64748b")
        self.assertEqual(pending_payload["stats"]["pending_count"], 2)
        self.assertEqual(pending_payload["stats"]["unit_count"], 0)

        q_pending = graph_engine.query_graph(
            self.conn, 1, "Which documents are pending syllabus alignment?"
        )
        self.assertEqual(len(q_pending["rows"]), 2)
        self.assertIn("PYQ_2025.pdf", q_pending["answer"])

        # 2. Now upload Course Handout -> rebuild automatically removes pending links and attaches units!
        _add_source(
            self.conn,
            name="Course_Handout.md",
            role="syllabus",
            spans=[
                {
                    "loc": "Lines 1-6",
                    "doc_type": "course_handout",
                    "body": (
                        "# CS201\n"
                        "Unit 1: Balanced Trees\nTopics: AVL Tree, B-Tree\n"
                        "Unit 2: Graph Algorithms\nTopics: Dijkstra, BFS\n"
                    ),
                }
            ],
        )
        graph_engine.rebuild_academic_graph(self.conn, 1)
        after_handout = graph_engine.get_graph_payload(self.conn, 1)

        self.assertEqual(after_handout["stats"]["pending_count"], 0)
        self.assertEqual(after_handout["stats"]["unit_count"], 2)
        self.assertEqual(after_handout["stats"]["fallback_units"], [1, 2])
        self.assertFalse(any(n["node_type"] == "pending_cluster" for n in after_handout["nodes"]))
        self.assertFalse(any(e["rel"] == "pending_syllabus" for e in after_handout["edges"]))

        # 3. Upload Unit 1 Practice Set -> Unit 1 transitions from Fallback to Standard Path!
        prac_id, _ = _add_source(
            self.conn,
            name="Unit1_Practice.md",
            role="tutorial",
            spans=[
                {
                    "loc": "Lines 1-4",
                    "doc_type": "practice_question",
                    "unit_number": 1,
                    "body": "Q1: Perform AVL Tree LL and LR rotations on keys 10, 20, 15.",
                }
            ],
        )
        graph_engine.rebuild_academic_graph(self.conn, 1)
        after_practice = graph_engine.get_graph_payload(self.conn, 1)

        self.assertEqual(after_practice["stats"]["fallback_units"], [2])
        self.assertEqual(after_practice["stats"]["standard_units"], [1])
        self.assertTrue(
            any(e["rel"] == "prepares_for" and e["unit_number"] == 1 for e in after_practice["edges"])
        )
        self.assertFalse(
            any(e["rel"] == "direct_pyq_fallback" and e["unit_number"] == 1 for e in after_practice["edges"])
        )

        # 4. Delete Unit 1 Practice Set -> Unit 1 transitions back to Fallback Path automatically!
        self.conn.execute("delete from source where id=?", (prac_id,))
        graph_engine.rebuild_academic_graph(self.conn, 1)
        after_delete = graph_engine.get_graph_payload(self.conn, 1)
        self.assertEqual(after_delete["stats"]["fallback_units"], [1, 2])
        self.assertEqual(after_delete["stats"]["standard_units"], [])

    def test_dual_storage_json_artifacts_and_import_order_invariance(self):
        # Workspace 1 uses forward order with dual_storage-style .json artifacts
        processed_dir = Path(self.temp.name) / "processed" / "w_1"
        processed_dir.mkdir(parents=True, exist_ok=True)

        self._populate_full_course(order=["handout", "ppt1", "ppt2", "practice1", "pyq2025", "pyq2024"])
        # Attach a dual-storage JSON artifact for an extra Unit 3 PPT (without unit_number in filename)
        extra_id, _ = _add_source(
            self.conn,
            name="DP_Lecture_Slides.pptx",
            role="lecture",
            spans=[{"loc": "Slide 1", "body": "Memoization and tabulation notes."}],
        )
        json_file = processed_dir / f"{extra_id}_dp_lecture_slides.json"
        json_file.write_text(
            json.dumps(
                {
                    "doc_type": "unit_ppt",
                    "course_name": "CS201 Data Structures",
                    "unit_number": 3,
                    "unit_title": "Dynamic Programming",
                    "topics": ["Knapsack", "Memoization"],
                    "summary_tag": "DP Memoization Slides",
                }
            ),
            encoding="utf-8",
        )
        self.conn.execute("update source set json_path=? where id=?", (str(json_file), extra_id))
        graph_engine.rebuild_academic_graph(self.conn, 1, processed_root=processed_dir.parent)
        p1 = graph_engine.get_graph_payload(self.conn, 1)
        self.assertTrue(
            any(
                e["rel"] == "taught_in"
                and e["a_type"] == "unit"
                and e["a_id"].startswith("unit:")
                and e["a_id"].endswith(":3")
                and e["b"] == "DP_Lecture_Slides.pptx"
                for e in p1["edges"]
            )
        )

        # Import-order permutation invariance on Workspace 2 vs Workspace 3
        self.conn.execute("insert into work(id, name) values(2, 'Order Forward'), (3, 'Order Reverse')")
        self._populate_full_course(
            order=["handout", "ppt1", "ppt2", "practice1", "pyq2025", "pyq2024"]
        )
        w2_conn = self.conn
        # Populate w=2 and w=3 cleanly
        for wid, order in [
            (2, ["handout", "ppt1", "ppt2", "practice1", "pyq2025", "pyq2024"]),
            (3, ["pyq2024", "pyq2025", "practice1", "ppt2", "ppt1", "handout"]),
        ]:
            for key in order:
                if key == "handout":
                    _add_source(
                        w2_conn,
                        w=wid,
                        name="Course_Handout.md",
                        role="syllabus",
                        spans=[
                            {
                                "loc": "Lines 1-6",
                                "doc_type": "course_handout",
                                "body": "# CS201\nUnit 1: Trees\nTopics: AVL Tree\nUnit 2: Graphs\nTopics: Dijkstra\n",
                            }
                        ],
                    )
                elif key == "ppt1":
                    _add_source(
                        w2_conn,
                        w=wid,
                        name="Unit1_Slides.pptx",
                        role="lecture",
                        spans=[{"loc": "Slide 1", "doc_type": "unit_ppt", "unit_number": 1, "body": "AVL Tree slides."}],
                    )
                elif key == "ppt2":
                    _add_source(
                        w2_conn,
                        w=wid,
                        name="Unit2_Notes.pdf",
                        role="lecture",
                        spans=[{"loc": "Page 1", "doc_type": "unit_ppt", "unit_number": 2, "body": "Dijkstra notes."}],
                    )
                elif key == "practice1":
                    _add_source(
                        w2_conn,
                        w=wid,
                        name="Unit1_Practice.md",
                        role="tutorial",
                        spans=[{"loc": "Lines 1-2", "doc_type": "practice_question", "unit_number": 1, "body": "Q1: AVL Tree rotation."}],
                    )
                elif key == "pyq2025":
                    _add_source(
                        w2_conn,
                        w=wid,
                        name="PYQ_2025.pdf",
                        role="exam",
                        year=2025,
                        spans=[{"loc": "Page 1", "doc_type": "pyq", "body": "Q1: AVL Tree balancing.\nQ2: Dijkstra algorithm."}],
                    )
                elif key == "pyq2024":
                    _add_source(
                        w2_conn,
                        w=wid,
                        name="PYQ_2024.pdf",
                        role="exam",
                        year=2024,
                        spans=[{"loc": "Page 1", "doc_type": "pyq", "body": "Q1: Dijkstra trace."}],
                    )
            graph_engine.rebuild_academic_graph(w2_conn, wid)

        g2 = graph_engine.get_graph_payload(w2_conn, 2)
        g3 = graph_engine.get_graph_payload(w2_conn, 3)
        sig2 = [(e["a"], e["rel"], e["b"], e["style"], e["support_count"]) for e in g2["edges"]]
        sig3 = [(e["a"], e["rel"], e["b"], e["style"], e["support_count"]) for e in g3["edges"]]
        self.assertEqual(sig2, sig3)
        self.assertEqual(g2["stats"], g3["stats"])

    def test_query_graph_and_rag_context_and_filters(self):
        ids = self._populate_full_course()
        graph_engine.rebuild_academic_graph(self.conn, 1)

        # 1. Fallback units query
        q_fb = graph_engine.query_graph(
            self.conn, 1, "Which units have PYQs but no practice questions?"
        )
        self.assertEqual({r["unit_number"] for r in q_fb["rows"]}, {2, 3})
        self.assertIn("Unit 2", q_fb["answer"])
        self.assertIn("Unit 3", q_fb["answer"])
        self.assertTrue(q_fb["candidates"])

        # 2. Specific unit PYQs query
        q_u3 = graph_engine.query_graph(self.conn, 1, "List all Unit 3 PYQs")
        self.assertEqual(len(q_u3["rows"]), 1)
        self.assertIn("Knapsack", q_u3["answer"])
        self.assertEqual(q_u3["candidates"][0]["unit_number"], 3)

        # 3. Syllabus coverage query
        q_cov = graph_engine.query_graph(self.conn, 1, "Show syllabus coverage across units")
        self.assertEqual([r["unit_number"] for r in q_cov["rows"]], [1, 2, 3])
        self.assertEqual([r["path_type"] for r in q_cov["rows"]], ["standard", "fallback", "fallback"])

        # 4. RAG context traversal from Unit 1 PYQ -> pulls Unit 1 PPT + Unit 1 Practice Question!
        pyq_sid = ids["pyq2025"][0]
        rag_ctx = graph_engine.get_graph_context_for_rag(
            self.conn,
            1,
            unit_number=1,
            topics=["AVL Tree"],
            source_ids=[pyq_sid],
            limit=6,
        )
        self.assertTrue(rag_ctx)
        returned_names = {c["name"] for c in rag_ctx}
        self.assertIn("Unit1_Slides.pptx", returned_names)
        self.assertIn("Unit1_Practice.md", returned_names)
        for item in rag_ctx:
            self.assertIn("id", item)
            self.assertIn("graph_reason", item)
            self.assertEqual(item["unit_number"], 1)

        # 5. Filter by node_id and approved_only=1
        u2_graph = graph_engine.get_graph_payload(self.conn, 1, node_id="unit:2")
        self.assertTrue(any(e["rel"] == "taught_in" and e["b"] == "Unit2_Notes.pdf" for e in u2_graph["edges"]))

        self.conn.execute("update source set approved=0 where id=?", (ids["practice1"][0],))
        approved_payload = graph_engine.get_graph_payload(self.conn, 1, approved_only=1)
        self.assertEqual(approved_payload["stats"]["fallback_units"], [1, 2, 3])

        # 6. Additional query_graph variants: missing practice, 2025 PYQs, cross-links
        q_missing = graph_engine.query_graph(self.conn, 1, "Which units are missing practice questions?")
        self.assertEqual({r["unit_number"] for r in q_missing["rows"]}, {2, 3})

        q_2025 = graph_engine.query_graph(self.conn, 1, "List all 2025 PYQs")
        self.assertEqual(len(q_2025["rows"]), 2)
        self.assertIn("2025 PYQs", q_2025["answer"])

        q_cross = graph_engine.query_graph(self.conn, 1, "Show cross-links across papers")
        self.assertTrue(q_cross["rows"])
        self.assertIn("shares_topic", q_cross["answer"])

    def test_legacy_direct_sql_links_and_truncation_and_search(self):
        sid = self.conn.execute(
            "insert into source(w,name,status,approved) values(1,'notes','Ready',0)"
        ).lastrowid
        pid = self.conn.execute(
            "insert into span(s,loc,body) values(?,'Page 1','text')", (sid,)
        ).lastrowid
        self.conn.executemany(
            "insert into link(p,a,rel,b) values(?,'Project','uses',?)",
            [(pid, f"Item {i}") for i in range(181)],
        )
        initial = graph_engine.get_graph_payload(self.conn, 1)
        self.assertTrue(initial["truncated"])
        self.assertEqual(initial["total_edges"], 181)
        self.assertEqual(len(initial["edges"]), 180)

        filtered = graph_engine.get_graph_payload(self.conn, 1, q="ITEM 180")
        self.assertFalse(filtered["truncated"])
        self.assertEqual([e["b"] for e in filtered["edges"]], ["Item 180"])

        approved_only = graph_engine.get_graph_payload(self.conn, 1, approved_only=1, q="Item")
        self.assertEqual(approved_only["edges"], [])

    def test_ingest_ai_tagger_dual_storage_pipeline_integration(self):
        import ai_tagger
        import dual_storage
        import ingest

        base_dir = Path(self.temp.name) / "data"
        handout_bytes = (
            b"# CS301 Operating Systems\n"
            b"## Unit 1: Process Scheduling\n"
            b"Topics: Round Robin, Priority Scheduling, Context Switch\n"
            b"## Unit 2: Virtual Memory\n"
            b"Topics: Page Replacement, LRU, Thrashing\n"
        )
        ppt1_bytes = (
            b"# Unit 1 Lecture Notes\n"
            b"Round Robin scheduling allocates a fixed time quantum to each process.\n"
        )
        pyq_bytes = (
            b"# CS301 Exam 2025\n"
            b"Q1 (10 marks): Compare Round Robin and Priority Scheduling.\n"
            b"Q2 (12 marks): Trace LRU Page Replacement on a reference string.\n"
        )

        # Ingest + AI-tag PYQ first (out-of-order, before Course Handout)
        parsed_pyq = ingest.parse_document("PYQ_2025.md", pyq_bytes, [])
        enriched_pyq = ai_tagger.enrich_document("PYQ_2025.md", parsed_pyq, category="PYQ")
        pyq_sid, _ = _add_source(
            self.conn,
            name="PYQ_2025.md",
            role="exam",
            year=2025,
            spans=[{"loc": u["loc"], "body": u["body"], "doc_type": "pyq"} for u in parsed_pyq["units"]],
        )
        paths_pyq = dual_storage.save_dual_artifacts(
            str(base_dir), 1, pyq_sid, "PYQ_2025.md", enriched_pyq, parsed_pyq
        )
        self.conn.execute(
            "update source set md_path=?, json_path=? where id=?",
            (paths_pyq["md_path"], paths_pyq["json_path"], pyq_sid),
        )
        graph_engine.rebuild_academic_graph(self.conn, 1, processed_root=str(base_dir))
        p_pending = graph_engine.get_graph_payload(self.conn, 1)
        self.assertEqual(p_pending["stats"]["pending_count"], 1)

        # Now ingest Course Handout & Unit 1 PPT -> re-links automatically!
        parsed_ho = ingest.parse_document("Course_Handout.md", handout_bytes, [])
        enriched_ho = ai_tagger.enrich_document("Course_Handout.md", parsed_ho, category="Course Handout")
        ho_sid, _ = _add_source(
            self.conn,
            name="Course_Handout.md",
            role="syllabus",
            spans=[{"loc": u["loc"], "body": u["body"], "doc_type": "course_handout"} for u in parsed_ho["units"]],
        )
        paths_ho = dual_storage.save_dual_artifacts(
            str(base_dir), 1, ho_sid, "Course_Handout.md", enriched_ho, parsed_ho
        )
        self.conn.execute(
            "update source set md_path=?, json_path=? where id=?",
            (paths_ho["md_path"], paths_ho["json_path"], ho_sid),
        )

        parsed_ppt = ingest.parse_document("Unit1_Notes.md", ppt1_bytes, [])
        enriched_ppt = ai_tagger.enrich_document(
            "Unit1_Notes.md", parsed_ppt, syllabus_context=enriched_ho["syllabus_units"], category="Unit PPT / Notes"
        )
        ppt_sid, _ = _add_source(
            self.conn,
            name="Unit1_Notes.md",
            role="lecture",
            spans=[{"loc": u["loc"], "body": u["body"], "doc_type": "unit_ppt"} for u in parsed_ppt["units"]],
        )
        paths_ppt = dual_storage.save_dual_artifacts(
            str(base_dir), 1, ppt_sid, "Unit1_Notes.md", enriched_ppt, parsed_ppt
        )
        self.conn.execute(
            "update source set md_path=?, json_path=? where id=?",
            (paths_ppt["md_path"], paths_ppt["json_path"], ppt_sid),
        )

        rebuilt = graph_engine.rebuild_academic_graph(self.conn, 1, processed_root=str(base_dir))
        self.assertEqual(rebuilt["stats"]["pending_count"], 0)
        self.assertEqual(rebuilt["stats"]["unit_count"], 2)
        self.assertEqual(rebuilt["stats"]["fallback_units"], [1, 2])

    def test_no_cross_db_or_mismatched_source_artifact_leak(self):
        # 1. In-memory DB with processed_root=None must never read artifacts from repo data/processed
        mem_conn = _init_minimal_db(":memory:")
        self.addCleanup(mem_conn.close)
        sid = mem_conn.execute(
            "insert into source(w,name,status,approved) values(1,'notes','Ready',1)"
        ).lastrowid
        pid = mem_conn.execute(
            "insert into span(s,loc,body) values(?,'Page 1','text')", (sid,)
        ).lastrowid
        mem_conn.execute("insert into link(p,a,rel,b) values(?,'Project','uses','Item 0')", (pid,))
        payload = graph_engine.get_graph_payload(mem_conn, 1)
        self.assertEqual(payload["total_edges"], 1)
        self.assertEqual(payload["stats"]["pending_count"], 0)

        # 2. Mismatched source_name artifact in processed/w_1 must not bind to a different source id
        stale_dir = Path(self.temp.name) / "processed" / "w_1"
        stale_dir.mkdir(parents=True, exist_ok=True)
        (stale_dir / "1_other_doc.json").write_text(
            json.dumps({"workspace_id": 1, "source_id": 1, "source_name": "other_doc.pdf", "doc_type": "pyq"}),
            encoding="utf-8",
        )
        sid2, pids = _add_source(
            self.conn,
            name="plain_doc.txt",
            spans=[{"loc": "Lines 1-1", "body": "Plain text only"}],
            links=[("Alpha", "relates to", "Beta")],
        )
        self.assertEqual(sid2, 1)
        self.assertTrue(pids)
        graph_engine.rebuild_academic_graph(self.conn, 1)
        out = graph_engine.get_graph_payload(self.conn, 1)
        self.assertEqual(out["stats"]["pending_count"], 0)
        self.assertEqual(len(out["edges"]), 1)

    def test_multicourse_unit_collision_isolation_and_dsa_q23a_traversal(self):
        import rag_engine

        # Two courses (OS and DSA) in the SAME workspace, both with Unit 1 and overlapping topic names.
        _add_source(
            self.conn,
            w=1,
            name="OS_Course_Handout.md",
            role="syllabus",
            spans=[
                {
                    "loc": "Unit 1",
                    "doc_type": "course_handout",
                    "course_name": "Operating Systems",
                    "unit_number": 1,
                    "unit_title": "Process Synchronization",
                    "body": "# Operating Systems\nUnit 1: Process Synchronization\nTopics: Deadlocks, Mutex, Scheduling\n",
                }
            ],
        )
        _add_source(
            self.conn,
            w=1,
            name="OS_Unit1_Notes.md",
            role="lecture",
            spans=[
                {
                    "loc": "Page 4",
                    "doc_type": "unit_ppt",
                    "course_name": "Operating Systems",
                    "unit_number": 1,
                    "unit_title": "Process Synchronization",
                    "topics": ["Deadlocks", "Scheduling"],
                    "body": "OS Unit 1 Notes: Coffman conditions and mutex scheduling.",
                }
            ],
        )
        _add_source(
            self.conn,
            w=1,
            name="DSA_Course_Handout.md",
            role="syllabus",
            spans=[
                {
                    "loc": "Unit 1",
                    "doc_type": "course_handout",
                    "course_name": "Data Structures and Algorithms",
                    "unit_number": 1,
                    "unit_title": "Algorithm Design and DP",
                    "body": "# Data Structures and Algorithms\nUnit 1: Algorithm Design and DP\nTopics: Dynamic Programming, Scheduling, Optimal Substructure\n",
                }
            ],
        )
        dsa_notes_sid, (dsa_note_pid,) = _add_source(
            self.conn,
            w=1,
            name="DSA_Unit1_Notes.md",
            role="lecture",
            spans=[
                {
                    "loc": "Page 12",
                    "doc_type": "unit_ppt",
                    "course_name": "Data Structures and Algorithms",
                    "unit_number": 1,
                    "unit_title": "Algorithm Design and DP",
                    "topics": ["Dynamic Programming", "Optimal Substructure"],
                    "body": "DSA Unit 1 Notes: Dynamic Programming solves overlapping subproblems via memoization.",
                }
            ],
        )
        dsa_pyq_sid, (dsa_q23_pid,) = _add_source(
            self.conn,
            w=1,
            name="DSA_May_2026_Paper.pdf",
            role="exam",
            year=2026,
            spans=[
                {
                    "loc": "Page 2",
                    "doc_type": "pyq",
                    "course_name": "Data Structures and Algorithms",
                    "unit_number": 1,
                    "topics": ["Dynamic Programming"],
                    "body": "Q23(a): Explain Dynamic Programming and optimal substructure with an example.",
                }
            ],
        )
        graph_engine.rebuild_academic_graph(self.conn, 1)

        unit_rows = self.conn.execute(
            "select node_id, course_key, unit_number, unit_title from kg_node where w=1 and node_type='unit' order by node_id"
        ).fetchall()
        self.assertEqual(len(unit_rows), 2)
        self.assertEqual(len({r["node_id"] for r in unit_rows}), 2)
        self.assertEqual(len({r["course_key"] for r in unit_rows}), 2)

        # Cross-course isolation: no edge may bridge Operating Systems and DSA sources/units
        cross_edges = self.conn.execute(
            "select e.edge_id, a.course_key as ca, b.course_key as cb "
            "from kg_edge e "
            "join kg_node a on a.w=e.w and a.node_id=e.src_id "
            "join kg_node b on b.w=e.w and b.node_id=e.dst_id "
            "where e.w=1 and a.course_key<>'' and b.course_key<>'' and a.course_key<>b.course_key"
        ).fetchall()
        self.assertEqual(cross_edges, [])

        # Ask the concrete DSA May 2026 Q23(a) question and verify graph_status + course isolation
        rag_engine.ensure_rag_schema(self.conn)
        for col, ddl in (
            ("doc_type", "text not null default ''"),
            ("course_name", "text not null default ''"),
            ("unit_number", "integer"),
            ("unit_title", "text not null default ''"),
            ("summary_tag", "text not null default ''"),
            ("topics_json", "text not null default '[]'"),
        ):
            self.conn.execute(f"alter table source add column {col} {ddl}")
        self.conn.execute("update source set course_name='Operating Systems' where name like 'OS_%'")
        self.conn.execute("update source set course_name='Data Structures and Algorithms' where name like 'DSA_%'")
        self.conn.execute("create virtual table if not exists idx using fts5(title, body, tokenize='porter unicode61')")
        self.conn.execute("insert into idx(rowid, title, body) select id, loc, body from span")
        ret = rag_engine.hybrid_retrieve(
            self.conn,
            1,
            "Explain Q23(a) from my May 2026 DSA paper using my notes",
            scope={"source_id": dsa_pyq_sid, "span_id": dsa_q23_pid},
            limit=6,
        )
        self.assertEqual(ret["graph_status"], "ok")
        self.assertEqual(ret["graph_error"], "")
        self.assertTrue(ret["graph_context"])
        for g in ret["graph_context"]:
            self.assertNotIn("OS_", g["name"])
        for ref in ret["refs"]:
            self.assertNotIn("OS_", ref["name"])

        # Unscoped DSA query with overlapping term "Scheduling" stays inside DSA notes + DSA Q23(a)
        ctx_dsa = graph_engine.get_graph_context_for_rag(
            self.conn,
            1,
            topics=["Dynamic Programming", "Scheduling"],
            source_ids=[dsa_pyq_sid],
            query_text="Q23(a) May 2026 DSA paper Dynamic Programming",
        )
        self.assertTrue(any(item["s"] == dsa_notes_sid for item in ctx_dsa))
        self.assertFalse(any("OS_" in item["name"] for item in ctx_dsa))

    def test_legacy_kg_schema_migrates_without_missing_course_key_error(self):
        legacy = sqlite3.connect(":memory:")
        self.addCleanup(legacy.close)
        legacy.executescript(
            """
            create table kg_node(w integer not null, node_id text not null, label text not null, node_type text not null, color text not null, primary key(w, node_id));
            create table kg_edge(w integer not null, edge_id text not null, src_id text not null, dst_id text not null, rel text not null, primary key(w, edge_id));
            """
        )
        graph_engine.ensure_graph_schema(legacy)
        node_cols = {r[1] for r in legacy.execute("pragma table_info(kg_node)")}
        edge_cols = {r[1] for r in legacy.execute("pragma table_info(kg_edge)")}
        self.assertTrue({"course_key", "unit_key", "parent_id"}.issubset(node_cols))
        self.assertTrue({"course_key", "is_inferred"}.issubset(edge_cols))


if __name__ == "__main__":
    unittest.main()
