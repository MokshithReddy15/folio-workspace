"""Database schema, connection helpers, and migrations for Folio."""
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

# The newest ready revision of each filename is searchable. Earlier originals remain in Sources.
SCOPE = (
    "s.w=? and s.status='Ready' and "
    "s.id=(select max(new.id) from source new where new.w=s.w and new.name=s.name and new.status='Ready') "
    "and (?=0 or s.approved=1)"
)
EVIDENCE_SCOPE = "s.w=? and s.status='Ready' and (?=0 or s.approved=1)"
FIELDS = (
    "p.id,p.s,s.name,p.loc,p.body,"
    "coalesce(nullif(p.doc_type,''),coalesce(s.doc_type,'')) as doc_type,"
    "coalesce(nullif(p.course_name,''),coalesce(s.course_name,'')) as course_name,"
    "coalesce(p.unit_number,s.unit_number) as unit_number,"
    "coalesce(nullif(p.unit_title,''),coalesce(s.unit_title,'')) as unit_title,"
    "coalesce(p.topics_json,'[]') as topics_json,"
    "coalesce(nullif(p.summary_tag,''),coalesce(s.summary_tag,'')) as summary_tag,"
    "p.page_num"
)
JOIN = " from span p join source s on s.id=p.s "


@contextmanager
def connect_db(db_path):
    with closing(sqlite3.connect(db_path, timeout=30)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("pragma foreign_keys=on")
        with conn:
            yield conn


def ensure_columns(conn, table, columns):
    existing = {row[1] for row in conn.execute(f"pragma table_info({table})")}
    for name, ddl in columns:
        if name not in existing:
            conn.execute(f"alter table {table} add column {name} {ddl}")


def init_db(db_path, ensure_rag_fn, ensure_graph_fn):
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    with connect_db(db_path) as c:
        c.executescript(
            """
            pragma journal_mode=WAL;
            create table if not exists user(
                id integer primary key autoincrement,
                username text not null unique,
                password_hash text not null,
                salt text not null,
                role text not null default 'member',
                created integer not null
            );
            create table if not exists user_session(
                id integer primary key autoincrement,
                user_id integer not null references user(id) on delete cascade,
                token_hash text not null unique,
                expires integer not null,
                created integer not null
            );
            create table if not exists work(
                id integer primary key,
                name text not null,
                instructions text default '',
                rules text default '',
                approved_only integer default 0,
                chat_provider text not null default '',
                chat_model text not null default '',
                owner_id integer references user(id) on delete set null
            );
            create table if not exists workspace_member(
                w integer not null references work(id) on delete cascade,
                user_id integer not null references user(id) on delete cascade,
                role text not null default 'owner',
                created integer not null,
                primary key(w, user_id)
            );
            create table if not exists source(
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
                stage text not null default 'Uploaded',
                doc_type text not null default '',
                course_name text not null default '',
                unit_number integer,
                unit_title text not null default '',
                summary_tag text not null default '',
                topics_json text not null default '[]',
                md_path text not null default '',
                json_path text not null default '',
                category_hint text not null default '',
                unique(w, name, hash)
            );
            create table if not exists span(
                id integer primary key autoincrement,
                s integer references source(id) on delete cascade,
                loc text,
                body text,
                vec text,
                model text
            );
            create virtual table if not exists idx using fts5(title, body, tokenize='porter unicode61');
            create trigger if not exists clear_idx after delete on span begin delete from idx where rowid=old.id; end;
            create table if not exists link(
                id integer primary key,
                p integer references span(id) on delete cascade,
                a text,
                rel text,
                b text
            );
            create table if not exists conversation(
                id integer primary key autoincrement,
                w integer references work(id) on delete cascade,
                title text not null default 'New chat',
                created integer not null,
                updated integer not null
            );
            create table if not exists message(
                id integer primary key,
                w integer references work(id),
                q text,
                answer text,
                refs text,
                mode text,
                candidates text,
                cited text,
                reason text not null default '',
                conversation_id integer,
                intent text not null default '',
                scope_json text not null default '',
                graph_rows text not null default '[]',
                client_request_id text not null default '',
                graph_status text not null default '',
                graph_error text not null default '',
                created integer
            );
            create table if not exists pdf_refresh(
                s integer primary key references source(id) on delete cascade,
                state text not null,
                detail text not null default ''
            );
            create index if not exists by_source on span(s);
            create index if not exists by_span on link(p);
            create index if not exists by_subject on link(lower(a));
            create index if not exists by_object on link(lower(b));
            create index if not exists by_workspace on source(w, status);
            create index if not exists by_conv_work on conversation(w, updated desc, id desc);
            create index if not exists by_session_token on user_session(token_hash);
            create index if not exists by_session_user on user_session(user_id);
            create index if not exists by_ws_member_user on workspace_member(user_id, w);
            insert into work(id, name) select 1, 'Personal workspace' where not exists(select 1 from work);
            """
        )
        ensure_columns(
            c,
            "work",
            [
                ("chat_provider", "text not null default ''"),
                ("chat_model", "text not null default ''"),
                ("owner_id", "integer references user(id) on delete set null"),
            ],
        )
        ensure_columns(
            c,
            "source",
            [
                ("role", "text not null default ''"),
                ("year", "integer"),
                ("coverage", "text not null default '{}'"),
                ("stage", "text not null default 'Uploaded'"),
                ("doc_type", "text not null default ''"),
                ("course_name", "text not null default ''"),
                ("unit_number", "integer"),
                ("unit_title", "text not null default ''"),
                ("summary_tag", "text not null default ''"),
                ("topics_json", "text not null default '[]'"),
                ("md_path", "text not null default ''"),
                ("json_path", "text not null default ''"),
                ("category_hint", "text not null default ''"),
            ],
        )
        ensure_columns(
            c,
            "message",
            [
                ("candidates", "text"),
                ("cited", "text"),
                ("reason", "text not null default ''"),
                ("conversation_id", "integer"),
                ("intent", "text not null default ''"),
                ("scope_json", "text not null default ''"),
                ("graph_rows", "text not null default '[]'"),
                ("client_request_id", "text not null default ''"),
                ("graph_status", "text not null default ''"),
                ("graph_error", "text not null default ''"),
                ("created", "integer"),
            ],
        )
        c.execute(
            "create unique index if not exists by_msg_client_req "
            "on message(w, client_request_id) where client_request_id <> ''"
        )
        ensure_columns(c, "span", [("display_math", "text")])
        ensure_rag_fn(c)
        ensure_graph_fn(c)
        # Partial chunks from an interrupted initial import have no published citations.
        c.execute("delete from span where s in (select id from source where status in ('Queued','Processing'))")
        c.execute("delete from question_index where s in (select id from source where status in ('Queued','Processing'))")
        c.execute("update source set status='Queued',stage='Uploaded' where status='Processing'")
        c.execute("update source set stage='Graph Updated' where status='Ready' and (stage='' or stage='Uploaded')")
        c.execute("update source set stage='Failed' where status='Failed' and stage<>'Failed'")
        c.execute("update pdf_refresh set state='Queued' where state='Processing'")
