"""Exercise the same login, registration, reporting and admin routes as the browser."""
import sqlite3
import tempfile
import time
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from app import create_app
from app.models.database import initialize_database
from app.models.reports import analysis
from app.services.exercise_recognition import Features
from app.services.form_evaluator import FormEvaluator
from test_training import MEMBER, FakeVision, post, token


class PortalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.db"
        self.app = create_app(dict(TESTING=True, DATABASE=str(self.path), LOG_DIRECTORY=tmp.name))
        self.repo = self.app.extensions["training_repository"]
        self.trainer = self.app.extensions["training_service"]
        self.addCleanup(self.trainer.stop)
        self.admin = self.app.test_client()
        self.user = self.app.test_client()
        self.account = dict(username="member",password="member-pass")
        post(self.admin, "/admin/login", username="manager", password="admin-pass")

    def register_and_login(self):
        post(self.user, "/register", **self.account, **MEMBER)
        post(self.user, "/login", **self.account)
        self.assertEqual(self.user.get("/api/training/status").status_code, 200)

    def test_local_setup_only(self):
        app = create_app(dict(TESTING=True,DATABASE=str(self.path.parent / "empty.db")))
        remote = app.test_client()
        remote.environ_base["REMOTE_ADDR"]="192.168.1.122"
        self.assertEqual(post(remote,"/admin/login",**self.account).status_code,403)
        self.assertEqual(post(remote, "/register", **self.account, **MEMBER).location, "/login")
        self.assertEqual(post(remote, "/login", **self.account).json["destination"], "/training")
        self.assertEqual(remote.get("/admin").status_code, 403)
        local = app.test_client()
        self.assertEqual(post(local, "/admin/login", username="manager", password="admin-pass").json["destination"], "/admin")
        self.assertEqual(post(self.user, "/login", username="manager",password="admin-pass").json["destination"],"/training")
        self.assertEqual(self.user.get("/admin").status_code,403)

    def test_upgrade_releases_only_pending_members(self):
        for name in ("waiting", "active", "disabled", "removed"):
            post(self.user, "/register", username=name, password="member-pass", **MEMBER)
        with self.repo.connect() as db:
            db.execute("DELETE FROM schema_migrations WHERE version=5")
            db.execute("UPDATE users SET enabled=0, pending=1 WHERE username='waiting'")
            db.execute("UPDATE users SET enabled=0 WHERE username='disabled'")
            db.execute("UPDATE users SET enabled=-1 WHERE username='removed'")
        initialize_database(self.path)
        self.assertEqual(post(self.user, "/login", username="waiting", password="member-pass").json["destination"], "/training")
        with self.repo.connect() as db:
            states = {r["username"]: (r["enabled"], r["pending"]) for r in db.execute("SELECT * FROM users")}
        self.assertEqual(states, {"manager": (1, 0), "waiting": (1, 0), "active": (1, 0),
                                  "disabled": (0, 0), "removed": (-1, 0)})

    def test_tabs_and_logout(self):
        self.register_and_login()
        cookie = self.user.get_cookie("session")
        second = self.app.test_client()
        second.set_cookie("session",cookie.value)
        self.assertEqual(second.get("/api/training/status").status_code,401)
        self.assertNotIn("阿明",second.get("/profile",headers={"Accept":"text/html"}).text)
        self.assertIn("阿明",self.user.get("/profile").text)
        post(self.user,"/logout")
        self.assertEqual(self.user.get("/api/training/status").status_code,401)

    def test_registration_and_boundaries(self):
        bad=dict(MEMBER, height="nan")
        self.assertIn("请检查",post(self.user,"/register",**bad,**self.account).text)
        post(self.user,"/register",**MEMBER,**self.account)
        self.assertIn("注册成功",self.user.get("/login").text)
        self.assertIn("阿明",self.admin.get("/admin/users/2").text)
        self.assertFalse(post(self.user,"/admin/login",**self.account).is_json)
        post(self.user,"/login",**self.account)
        for url in ("/admin","/admin/users","/admin/runs","/admin/device","/admin/status","/admin/logs"):
            self.assertEqual(self.user.get(url).status_code,403)
        for url in ("/admin/stop","/admin/export","/admin/backup","/admin/users","/admin/runs/1/delete"):
            self.assertEqual(post(self.user,url).status_code,403)
        self.assertEqual(post(self.admin,"/admin/users",action="disable",id=1).status_code,400)

    def test_manage_edit_reset_and_close(self):
        self.register_and_login()
        post(self.user,"/profile",**dict(MEMBER, nickname="小白"))
        self.assertIn("小白",self.user.get("/profile").text)
        post(self.admin,"/admin/users",id=2,action="edit",username="newname",**dict(MEMBER,age="32"))
        self.assertIn("newname",self.user.get("/profile").text)
        post(self.admin,"/admin/users",id=2,action="reset",username="newname",password="fresh-pass")
        self.assertEqual(self.user.get("/api/training/status").status_code,401)
        post(self.user,"/login",username="newname",password="fresh-pass")
        self.assertEqual(self.user.get("/api/training/status").status_code,200)
        post(self.admin,"/admin/users",id=2,action="remove")
        self.assertEqual(self.user.get("/api/training/status").status_code,401)
        with self.repo.connect() as db:
            u = db.execute("SELECT * FROM users WHERE id=2").fetchone()
            self.assertIsNone(u["height"])
            self.assertEqual(u["enabled"],-1)
        self.assertEqual(post(self.admin,"/admin/users",action="create",**self.account,**MEMBER).status_code,302)

    def test_calendar_goals_and_reports(self):
        self.register_and_login()
        today = date(2026,1,1)
        run = self.repo.start(2)
        for i,(days,score,valid) in enumerate([(0,85,1),(0,78,1),(1,55,0),(1,80,1),(2,90,1),(4,100,1)]):
            at = datetime.combine(today-timedelta(days=days),datetime.min.time()).astimezone(timezone.utc).isoformat()
            self.repo.save_batch(run,i,[],("squat",score,{},valid,at))
        self.repo.finish(run,"completed")
        self.repo.set_goal(2,today.isoformat(),"squat",2)
        self.repo.set_goal(2,today.isoformat(),"curl",2)
        for period,length in (("day",7),("week",8),("month",12)):
            result = analysis(self.repo,2,period,today)
            self.assertEqual(result["form_rate"],66.7)
            self.assertEqual(result["goal_rate"],50.0)
            self.assertEqual(result["streak"],3)
            self.assertEqual(result["exercises"]["squat"]["best_set"],5)
            self.assertEqual(result["exercises"]["squat"]["best"],100)
            self.assertEqual(sum(result["buckets"].values()),5)
            self.assertEqual(len(result["buckets"]),length)
            self.assertEqual(self.user.get("/insights?period="+period).status_code,200)
        self.assertEqual(analysis(self.repo,1,"day",today)["reps"],0)

    def test_export_backup_and_delete(self):
        self.register_and_login()
        run = self.repo.start(2)
        self.assertEqual(post(self.admin,f"/admin/runs/{run}/delete",confirm=run).status_code,409)
        self.repo.save_batch(run,1,[(0.5,"squat","IDLE",{})],("squat",75,{"feedback":["角度不足"]},1,
            datetime.now(timezone.utc).isoformat()),[("squat","角度不足")])
        self.repo.finish(run,"completed")
        self.assertIn("角度不足",self.admin.get("/admin/runs/1").text)
        self.assertIn("member",self.admin.get("/admin/runs").text)
        text = post(self.admin,"/admin/export",user=2).text
        self.assertIn("角度不足",text)
        self.assertNotIn("member-pass",text)
        self.assertNotIn("角度不足",post(self.admin,"/admin/export",user=1).text)
        self.assertEqual(post(self.admin,"/admin/backup").status_code,302)
        with sqlite3.connect(next((self.path.parent/"backups").glob("*.sqlite3"))) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM logins").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM repetitions").fetchone()[0],1)
        self.assertEqual(post(self.admin,"/admin/runs/1/delete",confirm=1).status_code,302)
        self.assertEqual(self.user.get("/training/history/1").status_code,404)
        for table in ("training_runs","saved_batches","motion_samples","repetitions","feedback_events"):
            with self.repo.connect() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM "+table).fetchone()[0],0)
        self.assertIn("删除训练记录",self.admin.get("/admin/logs").text)

    def test_admin_force_stop_and_preview_scope(self):
        self.register_and_login()
        self.trainer.vision_factory=lambda _:FakeVision()
        with patch("app.services.motion.extract_features",return_value=None):
            post(self.user, "/api/training/start", exercise="pushup")
            deadline = time.monotonic()+2
            while self.trainer.status()["state"]=="starting" and time.monotonic()<deadline:
                time.sleep(.01)
            self.assertEqual(self.admin.get("/admin/status").json["username"],"member")
            self.assertEqual(post(self.admin,"/api/training/preview",run=1).status_code,403)
            ticket=post(self.user,"/api/training/preview",run=1).json["ticket"]
            image=self.user.get("/training/video?ticket="+ticket, environ_overrides={"HTTP_X_TAB_TOKEN":""},buffered=False)
            self.assertIn(b"test",next(image.response))
            image.close()
            self.assertEqual(self.app.test_client().get("/training/video?ticket="+ticket).status_code,401)
            self.assertEqual(post(self.admin,"/admin/stop",run_id=2).status_code,409)
            self.assertEqual(post(self.admin,"/admin/stop",run_id=1).status_code,202)
            self.assertTrue(self.trainer.stop())
        self.assertEqual(self.repo.detail(1,2)["run"]["status"],"completed")

    def test_sample_export_and_record_id(self):
        self.register_and_login()
        rid = self.repo.start(2)
        self.repo.save_batch(rid,1,[(.25,"squat","START",{"knee":123.4})])
        self.repo.finish(rid,"completed")
        for viewer in (self.user,self.admin):
            self.assertIn("123.4", post(viewer,"/training/history/1/samples").text)
        other = self.app.test_client()
        post(other,"/login",username="manager",password="admin-pass")
        self.assertEqual(post(other,"/training/history/1/samples").status_code,404)
        post(self.admin,"/admin/runs/1/delete",confirm=1)
        self.assertNotEqual(rid,self.repo.start(2))

    def test_form_token_and_disabled_account(self):
        post(self.user,"/register",**self.account,**MEMBER)
        session_id=self.admin.environ_base.pop("HTTP_X_TAB_TOKEN")
        response=self.admin.post("/admin/users",data=dict(action="disable",id=2,
                             csrf=token(self.admin),tab_token=session_id))
        self.assertEqual(response.status_code,302)
        self.assertEqual(self.admin.get("/admin/status").status_code,401)
        self.assertIn("账号已停用",post(self.user,"/login",**self.account).text)
        self.assertIn("已被使用",post(self.user,"/register",**self.account,**MEMBER).text)

    def test_phase_angles(self):
        samples=[Features("left",a,None,15,.1,.9) for a in (165,135,92,120,160)]
        result=FormEvaluator().evaluate("squat",samples)
        self.assertEqual([result.angles[k]["knee"] for k in ("start","peak","end")],[165,92,160])
        self.assertIsNone(result.angles["peak"]["elbow"])
