"""End-to-end tests with isolated on-disk SQLite; production uses PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
import os
import tempfile
import unittest
from pathlib import Path
from threading import Barrier
from unittest.mock import patch
from fastapi.testclient import TestClient
from api.main import app
from api.schemas.experiments import AnalysisPlanView
from database.workspaces import WorkspaceStore

class VariantTwoTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{"AB_TEST_SQLITE_PATH":str(Path(self.tmp.name)/"variant.db"),
           "AB_API_KEY":"legacy-secret","VARIANT_ADMIN_SETUP_TOKEN":"test-admin-setup-token-only-123456789"},clear=True)
        self.env.start()
        self.headers={"X-Variant-Request":"1"}
        self.a=TestClient(app)
        self.b=TestClient(app)
        self.api="/api/v2"
        self.aw=self.register(self.a,"alice")
        self.bw=self.register(self.b,"bob")
        self.ah={**self.headers,"X-Workspace-ID":self.aw}
        self.bh={**self.headers,"X-Workspace-ID":self.bw}
    def tearDown(self):
        self.a.close();self.b.close();self.env.stop();self.tmp.cleanup()
    def register(self,client,name):
        r=client.post(self.api+"/auth/signup",headers=self.headers,json={"name":name,"email":name+"@example.test","password":"long-test-passphrase"})
        self.assertEqual(r.status_code,201,r.text)
        return client.get(self.api+"/me").json()["workspaces"][0]["id"]
    def request(self,client,method,path,headers=None,**kwargs):
        return client.request(method,self.api+path,headers=headers or self.ah,**kwargs)
    def experiment(self,client,headers,slug="checkout"):
        r=self.request(client,"POST","/experiments",headers,json={"experiment_id":slug,"name":"Checkout","control":"A","treatment":"B"})
        self.assertEqual(r.status_code,201,r.text)
        self.assertEqual(self.request(client,"POST","/experiments/"+slug+"/status/running",headers).status_code,200)

    def test_analysis_plan_is_editable_before_launch_and_locked_after_launch(self):
        slug = "planned"
        experiment = "/experiments/" + slug
        path = experiment + "/analysis-plan"
        draft = {"experiment_id": slug, "name": "Planned", "control": "A", "treatment": "B",
                 "primary_metric": "order", "treatment_allocation": 0.35}
        self.assertEqual(self.request(self.a, "POST", "/experiments", json=draft).status_code, 201)
        self.assertIsNone(self.request(self.a, "GET", path).json()["plan"])
        plan = {"alpha": 0.05, "target_sample_size": 1000, "observation_window_hours": 24,
                "checkpoints": [500, 1000]}
        saved = self.request(self.a, "PUT", path, json=plan)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json(), {
            "status": "draft", "primary_metric": "order", "treatment_allocation": 0.35,
            "plan": {**plan, "locked_at": None},
        })
        for invalid in (
            {"alpha": 0}, {"alpha": 0.3}, {"target_sample_size": 1},
            {"observation_window_hours": 0}, {"observation_window_hours": 8761},
            {"checkpoints": [500, 500, 1000]}, {"checkpoints": [750, 500, 1000]},
            {"checkpoints": [500, 999]}, {"checkpoints": [200, 400, 600, 800, 1000]},
            {"checkpoints": [500.5, 1000]}, {"locked_at": None},
        ):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.request(self.a, "PUT", path, json={**plan, **invalid}).status_code, 422)
        self.assertEqual(self.request(self.a, "GET", path).json(), saved.json())
        updated = {**plan, "checkpoints": [1000]}
        self.assertEqual(self.request(self.a, "PUT", path, json=updated).status_code, 200)

        locked_plan = None
        for status in ("running", "paused", "running", "completed"):
            with self.subTest(status=status):
                transition = self.request(self.a, "POST", experiment + "/status/" + status)
                self.assertEqual(transition.status_code, 200, transition.text)
                blocked = self.request(self.a, "PUT", path, json=plan)
                self.assertEqual(blocked.status_code, 400, blocked.text)
                self.assertIn("while the experiment is a draft", blocked.json()["detail"])
                persisted = self.request(self.a, "GET", path).json()
                self.assertEqual(persisted["status"], status)
                if locked_plan is None:
                    locked_plan = persisted["plan"]
                    self.assertTrue(locked_plan["locked_at"])
                self.assertEqual(persisted["plan"], {**updated, "locked_at": locked_plan["locked_at"]})
        reopened = WorkspaceStore(sqlite_path=str(Path(self.tmp.name) / "variant.db"))
        reopened.initialize()
        restored = AnalysisPlanView.model_validate(reopened.experiment_analysis_plan(self.aw, slug))
        self.assertEqual(restored.model_dump(mode="json")["plan"], locked_plan)

    def test_analysis_plan_access_is_workspace_scoped(self):
        draft = {"experiment_id": "shared-slug", "name": "Draft", "control": "A", "treatment": "B"}
        path = "/experiments/shared-slug/analysis-plan"
        plan = {"alpha": 0.05, "target_sample_size": 1000, "observation_window_hours": 24,
                "checkpoints": [1000]}
        self.assertEqual(self.request(self.a, "POST", "/experiments", json=draft).status_code, 201)
        self.assertEqual(self.request(self.b, "POST", "/experiments", self.bh, json=draft).status_code, 201)
        invite = self.request(self.a, "POST", "/invites", json={"role": "editor"}).json()["code"]
        with TestClient(app) as editor:
            editor_workspace = self.register(editor, "editor")
            joined = self.request(editor, "POST", "/workspaces/join",
                                  {**self.headers, "X-Workspace-ID": editor_workspace}, json={"code": invite})
            self.assertEqual(joined.status_code, 200, joined.text)
            self.assertEqual(self.request(editor, "PUT", path, json=plan).status_code, 200)
        self.assertIsNone(self.request(self.b, "GET", path, self.bh).json()["plan"])
        self.assertEqual(self.request(self.b, "GET", path, self.ah).status_code, 404)
        self.assertEqual(self.request(self.b, "PUT", path, self.ah, json=plan).status_code, 404)
        invite = self.request(self.a, "POST", "/invites", json={"role": "viewer"}).json()["code"]
        self.assertEqual(self.request(self.b, "POST", "/workspaces/join", self.bh, json={"code": invite}).status_code, 200)
        self.assertEqual(self.request(self.b, "GET", path, self.ah).json()["plan"], {**plan, "locked_at": None})
        self.assertEqual(self.request(self.b, "PUT", path, self.ah, json=plan).status_code, 403)
        self.experiment(self.a, self.ah, "unplanned")
        unplanned = "/experiments/unplanned/analysis-plan"
        self.assertIsNone(self.request(self.a, "GET", unplanned).json()["plan"])
        self.assertEqual(self.request(self.a, "PUT", unplanned, json=plan).status_code, 400)

    def test_analysis_plan_write_and_launch_serialize(self):
        slug = "plan-race"
        draft = {"experiment_id": slug, "name": "Draft", "control": "A", "treatment": "B"}
        self.assertEqual(self.request(self.a, "POST", "/experiments", json=draft).status_code, 201)
        store = WorkspaceStore(sqlite_path=str(Path(self.tmp.name) / "variant.db"))
        store.initialize()
        actor = self.a.get(self.api + "/me").json()["user"]["id"]
        original = {"alpha": .05, "target_sample_size": 1000, "observation_window_hours": 24,
                    "checkpoints": [1000]}
        updated = {**original, "checkpoints": [500, 1000]}
        store.save_experiment_analysis_plan(self.aw, actor, slug, original)
        gate = Barrier(2, timeout=5)

        def save():
            gate.wait()
            try:
                return store.save_experiment_analysis_plan(self.aw, actor, slug, updated)
            except ValueError as exc:
                self.assertIn("while the experiment is a draft", str(exc))
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            pending_save = pool.submit(save)
            gate.wait()
            store.experiment_transition(self.aw, actor, slug, "running")
            saved = pending_save.result()
        locked = store.experiment_analysis_plan(self.aw, slug)["plan"]
        self.assertTrue(locked["locked_at"])
        self.assertEqual(locked, {**(updated if saved else original), "locked_at": locked["locked_at"]})

    def test_same_slug_different_workspace_and_legacy_isolation(self):
        self.experiment(self.a,self.ah)
        self.assertEqual(self.request(self.b,"GET","/experiments",self.bh).json(),[])
        self.assertEqual(self.request(self.b,"GET","/experiments/checkout/report",self.bh).status_code,404)
        self.assertEqual(self.request(self.b,"GET","/experiments",self.ah).status_code,404)
        self.experiment(self.b,self.bh)
        self.assertEqual(self.request(self.a,"POST","/experiments/checkout/assign/participant",self.ah).status_code,200)
        payload={"experiment_id":"checkout","user_id":"participant","event_id":"e1","event_type":"conversion"}
        self.assertEqual(self.request(self.a,"POST","/events",self.ah,json=payload).status_code,201)
        self.assertEqual(self.request(self.a,"POST","/events",self.ah,json=payload).status_code,201)
        a=self.request(self.a,"GET","/experiments/checkout/report",self.ah).json()
        b=self.request(self.b,"GET","/experiments/checkout/report",self.bh).json()
        self.assertEqual(sum(x["conversions"] for x in a["metrics"].values()),1)
        self.assertEqual(sum(x["conversions"] for x in b["metrics"].values()),0)
        self.assertEqual(self.a.get("/experiments",headers={"X-API-Key":"legacy-secret"}).json(),[])
    def test_sessions_and_csrf(self):
        self.assertEqual(self.a.get(self.api+"/me").status_code,200)
        self.assertEqual(self.a.post(self.api+"/workspaces",json={"name":"Blocked"}).status_code,403)
        self.assertEqual(self.a.post(self.api+"/workspaces",headers={**self.headers,"Sec-Fetch-Site":"cross-site"},json={"name":"Blocked"}).status_code,403)
        self.assertEqual(self.a.post(self.api+"/auth/logout",headers=self.headers).status_code,200)
        self.assertEqual(self.a.get(self.api+"/me").status_code,401)
        self.assertEqual(self.a.post(self.api+"/auth/login",headers=self.headers,json={"email":"alice@example.test","password":"wrong"}).status_code,401)
        r=self.a.post(self.api+"/auth/login",headers=self.headers,json={"email":"alice@example.test","password":"long-test-passphrase"})
        self.assertEqual(r.status_code,200)
        self.assertIn("HttpOnly",r.headers["set-cookie"])
        self.assertIn("SameSite=lax",r.headers["set-cookie"])
        self.assertEqual(self.a.get(self.api+"/me").json()["workspaces"][0]["id"],self.aw)
    def test_team_invitation_viewer_and_removal(self):
        self.experiment(self.a,self.ah)
        code=self.request(self.a,"POST","/invites",self.ah,json={"role":"viewer"}).json()["code"]
        self.assertEqual(self.request(self.b,"POST","/workspaces/join",self.bh,json={"code":code}).status_code,200)
        self.assertEqual(self.request(self.b,"POST","/workspaces/join",self.bh,json={"code":code}).status_code,400)
        headers={**self.headers,"X-Workspace-ID":self.aw}
        self.assertEqual(self.request(self.b,"GET","/experiments",headers).status_code,200)
        self.assertEqual(self.request(self.b,"POST","/experiments/checkout/status/paused",headers).status_code,403)
        self.assertEqual(self.request(self.b,"GET","/keys",headers).status_code,403)
        self.assertEqual(self.request(self.b,"GET","/members",headers).status_code,403)
        uid=self.b.get(self.api+"/me").json()["user"]["id"]
        self.assertEqual(self.request(self.a,"DELETE","/members/"+uid,self.ah).status_code,200)
        self.assertEqual(self.request(self.b,"GET","/experiments",headers).status_code,404)
    def test_sdk_and_revocation(self):
        self.experiment(self.a,self.ah)
        self.experiment(self.b,self.bh,"secret-test")
        r=self.request(self.a,"POST","/keys",self.ah,json={"name":"server"})
        self.assertEqual(r.status_code,201,r.text)
        key=r.json()
        sdk={"Authorization":"Bearer "+key["key"]}
        self.assertNotIn(key["key"],self.request(self.a,"GET","/keys",self.ah).text)
        self.assertEqual(self.request(self.a,"POST","/sdk/assign",sdk,json={"experiment_id":"secret-test","user_id":"u"}).status_code,404)
        payload={"experiment_id":"checkout","user_id":"u"}
        first=self.request(self.a,"POST","/sdk/assign",sdk,json=payload)
        self.assertEqual(first.status_code,200,first.text)
        self.assertEqual(self.request(self.a,"POST","/sdk/assign",sdk,json=payload).json(),first.json())
        event={**payload,"event_id":"order1","event_type":"conversion"}
        self.assertEqual(self.request(self.a,"POST","/sdk/track",sdk,json=event).status_code,201)
        self.assertEqual(self.request(self.a,"POST","/sdk/track",sdk,json=event).status_code,201)
        self.assertEqual(self.request(self.a,"GET","/experiments",sdk).status_code,400) # cookie alone does not supply workspace
        self.assertEqual(self.request(self.a,"DELETE","/keys/"+key["id"],self.ah).status_code,200)
        self.assertEqual(self.request(self.a,"POST","/sdk/assign",sdk,json=payload).status_code,401)
        self.assertEqual(self.a.get("/variant-sdk.mjs").text,Path("sdk/variant-sdk.mjs").read_text())
    def test_admin_and_password_change(self):
        self.assertEqual(self.request(self.a,"GET","/admin/summary").status_code,403)
        self.assertEqual(self.request(self.a,"POST","/admin/claim",json={"code":"not-correct-token-123456789"}).status_code,403)
        self.assertEqual(self.request(self.a,"POST","/admin/claim",json={"code":os.environ["VARIANT_ADMIN_SETUP_TOKEN"]}).status_code,200)
        self.assertEqual(self.request(self.a,"GET","/admin/summary").json()["users"],2)
        self.assertEqual(self.request(self.b,"POST","/admin/claim",self.bh,json={"code":os.environ["VARIANT_ADMIN_SETUP_TOKEN"]}).status_code,400)
        self.assertEqual(self.request(self.a,"POST","/auth/password",json={"current":"long-test-passphrase","new":"long-change-passphrase"}).status_code,200)
        self.assertEqual(self.a.get(self.api+"/me").status_code,200)
        self.assertEqual(self.a.post(self.api+"/auth/logout",headers=self.headers).status_code,200)
        self.assertEqual(self.a.post(self.api+"/auth/login",headers=self.headers,json={"email":"alice@example.test","password":"long-test-passphrase"}).status_code,401)
        self.assertEqual(self.a.post(self.api+"/auth/login",headers=self.headers,json={"email":"alice@example.test","password":"long-change-passphrase"}).status_code,200)
    def test_workspace_create_and_import_scope(self):
        r=self.request(self.a,"POST","/workspaces",json={"name":"Second"})
        self.assertEqual(r.status_code,201)
        other={**self.headers,"X-Workspace-ID":r.json()["id"]}
        self.experiment(self.a,self.ah)
        self.experiment(self.a,other)
        csv={"csv":"user_id,event_id,event_type\nu1,order,conversion\nu2,,\n"}
        for h in [self.ah,other]:
            r=self.request(self.a,"POST","/experiments/checkout/import",h,json=csv)
            self.assertEqual(r.status_code,200,r.text)
            self.assertEqual(r.json()["events"],1)
            self.assertEqual(self.request(self.a,"POST","/experiments/checkout/import",h,json=csv).json()["duplicates"],1)

    def test_mobile_menu_exposes_sidebar_state(self):
        html=self.a.get("/").text
        self.assertIn('<aside class="sidebar" id="sidebar">',html)
        self.assertIn('aria-controls="sidebar" aria-expanded="false"',html)
        js=self.a.get("/dashboard.js").text
        self.assertIn('setAttribute("aria-expanded",String(open))',js)
        self.assertIn('setMobileMenu(false)',js)

if __name__=="__main__":
    unittest.main()
