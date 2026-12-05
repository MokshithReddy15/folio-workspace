import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
import zipfile
from pathlib import Path

import app as service
import launch_folio
from ingest import extract

class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ",{"ATLAS_CHAT_PROVIDER":"off"}))
        self.enterContext(patch.multiple(service, EMBED_MODEL="", GRAPH_MODEL=""))
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.enterContext(patch.object(service, "DB", Path(self.temp.name)/"test.sqlite"))
        service.init()
        self.client=service.app.test_client()
        self.headers={"X-Workspace-Request":"1"}
    def call(self,method,path,**kwargs):
        return self.client.open("/api/"+path,method=method,headers=self.headers,**kwargs)
    def upload(self,name,data,w=1):
        res=self.call("POST",f"w/{w}/sources",data={"files":(io.BytesIO(data),name)})
        self.assertEqual(res.status_code,202)
        self.assertTrue(service.process_one())
    def ask(self,q,w=1):
        res=self.call("POST",f"w/{w}/chat",json={"question":q})
        self.assertEqual(res.status_code,200)
        return json.loads(res.json["refs"])
    def test_upload_chat_graph_isolation(self):
        self.call("POST","w/1/example")
        while service.process_one(): pass
        refs=self.ask("Which supplier supplied the P7 bearing?")
        self.assertEqual({r["name"] for r in refs},{"Maintenance log.md","Purchasing ledger.csv"})
        self.assertIn("Northline",str(self.call("GET","w/1/graph").json))
        wid=self.call("POST","workspaces",json={"name":"Other"}).json["id"]
        self.assertEqual(self.ask("P7",wid),[])
        self.assertEqual(self.call("GET",f"w/{wid}/evidence/{refs[0]['id']}").status_code,404)
    def test_multiword_graph_route_requires_visible_bridge(self):
        self.upload("seminar.md", b"Evening seminar -> assigned reading -> Amber Journal")
        self.upload("archive.md", b"Amber Journal -> archived in -> Room Twelve")
        question = "Where is the reading for the Evening Seminar kept?"
        refs = self.ask(question)
        self.assertEqual({r["name"] for r in refs}, {"seminar.md", "archive.md"})
        archive = next(r for r in refs if r["name"] == "archive.md")
        self.call("PATCH", f"w/1/source/{archive['s']}", json={"approved":True})
        self.call("POST", "w/1/settings", json={"approved_only":True})
        self.assertEqual(self.ask(question), [])

    def test_revisions_rules_deletion(self):
        self.upload("plan.md",b"Budget ALPHA 1700")
        old=self.ask("ALPHA")[0]
        self.upload("plan.md",b"Budget BETA 2100")
        self.assertFalse(self.ask("ALPHA"))
        latest=self.ask("BETA")[0]
        self.call("POST","w/1/settings",json={"approved_only":True})
        self.assertFalse(self.ask("BETA"))
        self.call("PATCH",f"w/1/source/{latest['s']}",json={"approved":True})
        self.assertEqual(self.ask("BETA")[0]["id"],latest["id"])
        self.call("DELETE",f"w/1/source/{latest['s']}")
        self.assertEqual(self.call("GET",f"w/1/evidence/{latest['id']}").status_code,404)
        self.assertNotIn("2100",str(self.call("GET","w/1/chat").json))
        self.assertNotEqual(old["id"],latest["id"])
    def test_duplicate_and_failures(self):
        self.upload("a.md",b"Alpha.")
        self.call("POST","w/1/sources",data={"files":(io.BytesIO(b"Alpha."),"a.md")})
        self.assertFalse(service.process_one())
        self.upload("bad.pdf",b"incomplete")
        self.assertEqual(self.call("GET","w/1/sources").json[0]["status"],"Failed")
    def test_pdf_image_and_code(self):
        import pypdfium2 as pdfium
        from PIL import Image, ImageDraw, ImageFont
        img=Image.new("RGB",(900,130),"white")
        draw=ImageDraw.Draw(img)
        try: font=ImageFont.truetype("arial.ttf",40)
        except OSError: font=ImageFont.load_default(size=40)
        draw.text((15,25),"Project Cedar 204",font=font,fill="black")
        data=io.BytesIO()
        img.save(data,format="PDF",resolution=100)
        self.upload("scan.pdf",data.getvalue())
        citation=self.ask("Cedar")[0]
        self.assertEqual(citation["loc"],"Page 1")
        base=f"w/1/evidence/{citation['id']}"
        self.assertEqual(self.call("GET",base+"/page").mimetype,"image/png")
        self.assertIn("Reviewed",str(self.call("POST",base+"/links",json={"subject":"Cedar","relation":"has number","object":"204"}).json))
        archive=io.BytesIO()
        with zipfile.ZipFile(archive,"w") as z: z.writestr("src/pump.py","def bearing_lookup(): return 17")
        self.upload("repo.zip",archive.getvalue())
        self.assertIn("src/pump.py",self.ask("bearing_lookup")[0]["loc"])
    def test_mixed_pdf_native_heading_and_scanned_text(self):
        from PIL import Image, ImageDraw, ImageFont
        from PyPDF2 import PdfReader, PdfWriter
        from PyPDF2.generic import DictionaryObject, NameObject, DecodedStreamObject

        image = Image.new("RGB", (900, 250), "white")
        try:
            font = ImageFont.truetype("arial.ttf", 44)
        except OSError:
            font = ImageFont.load_default(size=44)
        ImageDraw.Draw(image).text((25, 110), "Archive code TOPAZ 742", font=font, fill="black")
        scan = io.BytesIO()
        image.save(scan, format="PDF", resolution=100)
        page = PdfReader(scan).pages[0]
        page["/Resources"][NameObject("/Font")] = DictionaryObject({
            NameObject("/F1"): DictionaryObject({
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            })
        })
        stream = DecodedStreamObject()
        stream.set_data(page.get_contents().get_data() + b"\nBT /F1 16 Tf 20 150 Td (Annual inspection appendix) Tj ET")
        page[NameObject("/Contents")] = stream
        writer = PdfWriter()
        writer.add_page(page)
        data = io.BytesIO()
        writer.write(data)
        self.upload("appendix.pdf",data.getvalue())
        hits = self.ask("TOPAZ")
        self.assertTrue(hits, "Scanned text below a digital heading must be searchable")
        self.assertEqual(hits[0]["loc"],"Page 1")
        passage = self.call("GET", f"w/1/evidence/{hits[0]['id']}").json["body"]
        self.assertEqual(passage.casefold().count("annual inspection appendix"), 1)
        self.assertIn("742", passage)
        with patch.dict(os.environ, {"FOLIO_USE_LITEPARSE": "0"}):
            with patch("ingest.ocr", side_effect=ValueError("test OCR unavailable")):
                issues = []
                self.assertEqual(list(extract("appendix.pdf",data.getvalue(),issues)),[("Page 1","Annual inspection appendix")])
                self.assertIn("test OCR unavailable",str(issues))

            with patch("ingest.ocr", side_effect=ValueError("legacy OCR unavailable")):
                self.upload("existing.pdf",data.getvalue())
            old=next(r for r in self.ask("inspection") if r["name"]=="existing.pdf")
            route=f"w/1/source/{old['s']}"
            evidence=f"w/1/evidence/{old['id']}"
            self.call("POST",evidence+"/links",json={"subject":"Appendix","relation":"documents","object":"inspection"})
            def refresh():
                self.assertEqual(self.call("PATCH",route,json={"refresh_ocr":True}).status_code,200)
            def state():
                return next(s for s in self.call("GET","w/1/sources").json if s["id"]==old["s"])
            refresh()
            refresh()
            with patch("ingest.ocr",side_effect=ValueError("offline")):
                self.assertTrue(service.process_one())
            self.assertEqual(state()["refresh_state"],"Failed")
            self.assertEqual(state()["spans"],1)
            self.assertFalse(service.process_one())
            refresh()
            self.assertEqual(self.call("GET",evidence).status_code,200)
            self.assertTrue(service.process_one())
            self.assertEqual(state()["refresh_state"],"Complete")
            self.assertEqual(state()["spans"],2)
            self.assertIn("existing.pdf",[r["name"] for r in self.ask("TOPAZ")])
            self.assertIn("Reviewed",str(self.call("GET",evidence+"/links").json))
            refresh()
            self.assertTrue(service.process_one())
            self.assertEqual(state()["spans"],2)

    def test_document_formats(self):
        parts={
          "docx":{"word/document.xml":"<document><p><t>Cedar Project</t></p></document>"},
          "pptx":{"ppt/slides/slide2.xml":"<slide><t>Cedar Project</t></slide>"},
          "xlsx":{"xl/workbook.xml":'<workbook xmlns:r="urn:r"><sheets><sheet name="Budget" r:id="a"/></sheets></workbook>',"xl/_rels/workbook.xml.rels":'<Relationships><Relationship Id="a" Target="worksheets/s1.xml"/></Relationships>',"xl/worksheets/s1.xml":'<worksheet><row r="1"><c r="A1" t="inlineStr"><is><t>Revenue</t></is></c></row><row r="2"><c r="A2"><v>204</v></c></row></worksheet>'}}
        for ext,files in parts.items():
            data=io.BytesIO()
            with zipfile.ZipFile(data,"w") as z:
                for path,body in files.items(): z.writestr(path,body)
            results=list(extract("test."+ext,data.getvalue(),[]))
            self.assertTrue(results)
            if ext=="xlsx": self.assertIn("A2 Revenue: 204",results[-1][1])
    def test_local_request_boundary(self):
        self.assertEqual(self.client.post("/api/workspaces",json={"name":"x"}).status_code,403)
        self.assertEqual(self.client.get("/",headers={"Host":"other.example"}).status_code,403)
        self.assertEqual(self.client.get("/").status_code,200)


class LauncherHealthTests(unittest.TestCase):
    def _mock_client(self, routes):
        class _Client:
            def open(self, target, timeout=1):
                entry = routes.get(target)
                if isinstance(entry, Exception):
                    raise entry
                return io.BytesIO(entry if isinstance(entry, bytes) else json.dumps(entry).encode("utf-8"))
        return _Client()

    def test_ready_checks_health_db_build_and_root(self):
        base = Path(launch_folio.__file__).resolve().parent
        expected_db = base / "data" / "workspace.sqlite"
        build_id = launch_folio.expected_build(base)
        url = "http://127.0.0.1:7864/"
        base_routes = {
            url: b"<title>Folio Workspace</title>",
            url + "api/workspaces": [{"id": 1, "name": "Personal workspace"}],
            url + "api/health": {
                "ok": True,
                "build": build_id,
                "db": str(expected_db),
                "db_resolved": str(expected_db.resolve()),
                "root": str(base),
                "pid": 1234,
            },
        }
        with patch.object(launch_folio, "build_opener", return_value=self._mock_client(base_routes)):
            self.assertTrue(launch_folio.ready(url))

        wrong_db = dict(base_routes)
        wrong_db[url + "api/health"] = dict(base_routes[url + "api/health"], db=str(base / "data" / "other.sqlite"), db_resolved=str((base / "data" / "other.sqlite").resolve()))
        with patch.object(launch_folio, "build_opener", return_value=self._mock_client(wrong_db)):
            status, detail = launch_folio.probe_server(url)
            self.assertEqual(status, "mismatch")
            self.assertIn("database", detail)

        wrong_build = dict(base_routes)
        wrong_build[url + "api/health"] = dict(base_routes[url + "api/health"], build="old-build")
        with patch.object(launch_folio, "build_opener", return_value=self._mock_client(wrong_build)):
            status, detail = launch_folio.probe_server(url, expected_build_id="2026.12.03-course")
            self.assertEqual(status, "mismatch")
            self.assertIn("build", detail)
            if build_id is not None:
                status, detail = launch_folio.probe_server(url)
                self.assertEqual(status, "mismatch")
                self.assertIn("build", detail)

        no_health = dict(base_routes)
        no_health[url + "api/health"] = HTTPError(url + "api/health", 404, "Not Found", {}, None)
        with patch.object(launch_folio, "build_opener", return_value=self._mock_client(no_health)):
            status, detail = launch_folio.probe_server(url)
            self.assertEqual(status, "mismatch")
            self.assertIn("404", detail)

        down = {url: URLError(ConnectionRefusedError("refused"))}
        with patch.object(launch_folio, "build_opener", return_value=self._mock_client(down)):
            status, _ = launch_folio.probe_server(url)
            self.assertEqual(status, "down")

    def test_main_reports_browser_open_failure_and_mismatch_without_spawning(self):
        stdout = io.StringIO()
        with (
            patch.object(launch_folio, "probe_server", return_value=("ready", "")),
            patch.object(launch_folio.webbrowser, "open", return_value=False) as open_mock,
            patch.object(launch_folio.subprocess, "Popen") as popen_mock,
            patch.dict(os.environ, {"FOLIO_START_VIEW": "settings"}),
            contextlib.redirect_stdout(stdout),
        ):
            launch_folio.main()
        open_mock.assert_called_once_with("http://127.0.0.1:7864/?view=settings", new=2)
        popen_mock.assert_not_called()
        self.assertIn("manually", stdout.getvalue())

        with (
            patch.object(launch_folio, "probe_server", return_value=("mismatch", "Stale Folio on port")),
            patch.object(launch_folio.subprocess, "Popen") as popen_mock,
        ):
            with self.assertRaises(SystemExit) as ctx:
                launch_folio.main()
            self.assertIn("Stale Folio on port", str(ctx.exception))
            popen_mock.assert_not_called()

    def test_probe_server_against_flask_health_endpoint(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        db_path = Path(folder) / "live.sqlite"
        other_db = Path(folder) / "other.sqlite"
        self.enterContext(patch.object(service, "DB", db_path))
        service.init()
        flask_client = service.app.test_client()

        class _FlaskOpener:
            def open(self, target, timeout=1):
                path = "/" + target.split("://", 1)[1].split("/", 1)[1]
                res = flask_client.get(path)
                if res.status_code >= 400:
                    raise HTTPError(target, res.status_code, res.status, {}, None)
                return io.BytesIO(res.data)

        url = "http://127.0.0.1:7864/"
        with patch.object(launch_folio, "build_opener", return_value=_FlaskOpener()):
            self.assertTrue(launch_folio.ready(url, expected_db=db_path))
            status, detail = launch_folio.probe_server(url, expected_db=other_db)
            self.assertEqual(status, "mismatch")
            self.assertIn("database", detail)
            status, detail = launch_folio.probe_server(url, expected_db=db_path, expected_build_id="wrong-build")
            self.assertEqual(status, "mismatch")
            self.assertIn("build", detail)


if __name__=="__main__": unittest.main()
