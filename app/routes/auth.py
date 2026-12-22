"""Independent, revocable browser-tab logins and account management."""
import hashlib
import hmac
import re
import secrets
import sqlite3
import time
from functools import wraps

from flask import (Blueprint, abort, current_app, flash, g, jsonify, redirect,
                   render_template, request, session)
from werkzeug.security import check_password_hash, generate_password_hash

from app.models.database import SCHEMA_VERSION
from app.models.training_repository import utc_now

auth = Blueprint("auth", __name__)


def repo():
    return current_app.extensions["training_repository"]


def audit(db, action, subject="", actor=None):
    db.execute("INSERT INTO audit_events(created_at,actor,action,subject) VALUES (?,?,?,?)",
               (utc_now(), actor if actor is not None else (g.user["id"] if g.user else None),
                action, str(subject)))


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def lookup(repository, token):
    with repository.connect() as db:
        return db.execute("""SELECT u.id,u.username,u.nickname,u.gender,u.age,u.height,u.weight,
            u.created_at,(u.admin AND l.management) admin FROM users u JOIN logins l
            ON u.id=l.user_id WHERE l.token=? AND u.enabled=1 AND NOT u.pending AND l.expires>?""",
            (digest(token), int(time.time()))).fetchone()


def csrf():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(24)
    return session["csrf"]


@auth.before_app_request
def check_request():
    if request.endpoint in ("static", "auth.health"):
        return
    g.admin_view = (request.path.startswith("/admin") or request.path in
                    ("/prototype", "/settings", "/api/status", "/export.csv")
                    or request.path.startswith("/api/benchmark"))
    public = request.endpoint in ("auth.login", "auth.register", "auth.admin_login", "dashboard.index")
    g.token = "" if public else request.headers.get("X-Tab-Token", "")
    if not public and not g.token and request.method == "POST":
        g.token = request.form.get("tab_token", "")
    if request.endpoint == "training.video" and not g.token:
        g.token = current_app.extensions["stream_tickets"].take(request.args.get("ticket"))
    g.user = lookup(repo(), g.token) if g.token else None
    if not g.user and not public:
        if (request.method == "GET" and "text/html" in request.headers.get("Accept", "")
                and not g.token and request.path != "/training/video"
                and not request.path.startswith("/api/")):
            return render_template("gate.html")
        if request.method == "POST" and request.form.get("tab_token"):
            return redirect("/admin/login" if g.admin_view else "/login")
        return jsonify(error="请先登录"), 401
    if g.admin_view and g.user and not g.user["admin"]:
        abort(403)
    if request.method == "POST":
        supplied = request.headers.get("X-CSRF-Token") or request.form.get("csrf", "")
        if not supplied or not hmac.compare_digest(supplied.encode(), session.get("csrf", "").encode()):
            abort(403, "页面已过期，请刷新")


@auth.after_app_request
def prevent_cache(response):
    if request.endpoint != "static":
        response.headers["Cache-Control"] = "no-store"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


def admin_only(fn):
    @wraps(fn)
    def checked(*args, **kwargs):
        if not g.user["admin"]:
            abort(403)
        return fn(*args, **kwargs)
    return checked


@auth.get("/health")
def health():
    return jsonify(service="workout-coach", schema=SCHEMA_VERSION)


def credentials(optional_password=False):
    name = request.form.get("username", "").strip()
    password = request.form.get("password", "")
    if not re.fullmatch(r"[\w.-]{1,32}", name):
        raise ValueError("账号支持 1 至 32 个汉字、字母、数字、点、下划线和短横线")
    if (password or not optional_password) and not 8 <= len(password) <= 128:
        raise ValueError("密码长度需要 8 至 128 个字符")
    return name, generate_password_hash(password) if password else None


def profile():
    nickname = request.form.get("nickname", "").strip()
    gender = request.form.get("gender")
    if not 1 <= len(nickname) <= 24 or gender not in ("男", "女", "其他", "不透露"):
        raise ValueError("请填写昵称并选择性别")
    try:
        age = int(request.form.get("age", ""))
        height = float(request.form.get("height", ""))
        weight = float(request.form.get("weight", ""))
    except ValueError:
        raise ValueError("请正确填写年龄、身高和体重") from None
    if not (1 <= age <= 120 and 40 <= height <= 260 and 5 <= weight <= 500):
        raise ValueError("请检查年龄、身高（厘米）和体重（公斤）的取值")
    return nickname, gender, age, round(height, 1), round(weight, 1)


def insert_member(db):
    name, hashed = credentials()
    return db.execute("""INSERT INTO users(username,password_hash,enabled,pending,nickname,gender,age,height,weight)
                         VALUES (?,?,1,0,?,?,?,?,?)""", (name, hashed, *profile())).lastrowid


@auth.route("/login", methods=["GET", "POST"])
@auth.route("/admin/login", methods=["GET", "POST"], endpoint="admin_login")
@auth.route("/register", methods=["GET", "POST"], endpoint="register")
def login():
    local = request.remote_addr in ("127.0.0.1", "::1")
    register = request.endpoint == "auth.register"
    management = request.endpoint == "auth.admin_login"
    setup = False
    if management:
        with repo().connect() as db:
            setup = not db.execute("SELECT 1 FROM users WHERE admin=1 AND enabled=1").fetchone()
    if request.method == "POST":
        try:
            if setup:
                if not local:
                    abort(403)
                name, hashed = credentials()
                with repo().connect() as db:
                    db.execute("BEGIN IMMEDIATE")
                    if db.execute("SELECT 1 FROM users WHERE admin=1 AND enabled=1").fetchone():
                        abort(409)
                    uid = db.execute("""INSERT INTO users(username,password_hash,admin,nickname)
                                        VALUES (?,?,1,?)""", (name, hashed, name)).lastrowid
                    audit(db, "创建管理员", uid, uid)
            elif register:
                with repo().connect() as db:
                    uid = insert_member(db)
                    audit(db, "用户注册", uid, uid)
                flash("注册成功，请输入账号和密码登录")
                return redirect("/login")
            else:
                with repo().connect() as db:
                    row = db.execute("SELECT * FROM users WHERE username=? AND enabled>=0",
                                     (request.form.get("username", "").strip(),)).fetchone()
                if (not row or (management and not row["admin"]) or
                        not check_password_hash(row["password_hash"], request.form.get("password", ""))):
                    raise ValueError("账号或密码有误，请检查登录入口")
                if not row["enabled"]:
                    raise ValueError("账号已停用，请联系管理员")
                uid = row["id"]
            token = secrets.token_urlsafe(32)
            with repo().connect() as db:
                db.execute("DELETE FROM logins WHERE expires<=?", (int(time.time()),))
                db.execute("INSERT INTO logins(token,user_id,expires,management) VALUES (?,?,?,?)",
                           (digest(token), uid, int(time.time()) + 86400, management))
                audit(db, "后台登录" if management else "用户登录", uid, uid)
            destination = "/admin" if management else "/training"
            if request.accept_mimetypes.best == "application/json":
                return jsonify(token=token, destination=destination)
            return render_template("signed_in.html", token=token, destination=destination)
        except sqlite3.IntegrityError:
            flash("这个账号已被使用")
        except ValueError as exc:
            flash(str(exc))
    return render_template("login.html", setup=setup, local=local, register=register,
                           management=management, member=request.form)


@auth.post("/logout")
def logout():
    with repo().connect() as db:
        db.execute("DELETE FROM logins WHERE token=?", (digest(g.token),))
        audit(db, "退出登录", g.user["id"])
    current_app.extensions["training_service"].request_stop(g.user["id"], testing=bool(g.user["admin"]))
    return redirect("/admin/login" if g.user["admin"] else "/login")


@auth.route("/profile", methods=["GET", "POST"])
def personal():
    if request.method == "POST":
        try:
            with repo().connect() as db:
                db.execute("UPDATE users SET nickname=?,gender=?,age=?,height=?,weight=? WHERE id=?",
                           (*profile(), g.user["id"]))
                audit(db, "修改个人资料", g.user["id"])
            flash("资料已保存")
            return redirect("/profile")
        except ValueError as exc:
            flash(str(exc))
    return render_template("profile.html", member=request.form if request.method == "POST" else g.user)


@auth.post("/admin/users")
@admin_only
def manage():
    uid = request.form.get("id", type=int)
    action = request.form.get("action")
    actions = {"create":"创建账号", "edit":"编辑账号", "enable":"启用账号",
               "disable":"禁用账号", "remove":"注销账号", "reset":"重置密码"}
    if action not in actions:
        abort(400)
    try:
        with repo().connect() as db:
            if action == "create":
                uid = insert_member(db)
            else:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT * FROM users WHERE id=? AND enabled>=0 AND admin=0", (uid,)).fetchone()
                if not row:
                    abort(400)
                if action == "edit":
                    name, _ = credentials(True)
                    db.execute("""UPDATE users SET username=?,nickname=?,gender=?,age=?,height=?,weight=?
                                  WHERE id=?""", (name, *profile(), uid))
                elif action == "reset":
                    _, hashed = credentials()
                    db.execute("UPDATE users SET password_hash=? WHERE id=?", (hashed, uid))
                elif action in ("enable", "disable"):
                    db.execute("UPDATE users SET enabled=?,pending=0 WHERE id=?", (action=="enable", uid))
                else:
                    db.execute("""UPDATE users SET username=?,password_hash='',nickname=NULL,gender=NULL,
                                  age=NULL,height=NULL,weight=NULL,enabled=-1,pending=0 WHERE id=?""",
                               (f"已注销#{uid}", uid))
                if action not in ("edit", "enable"):
                    db.execute("DELETE FROM logins WHERE user_id=?", (uid,))
            audit(db, actions[action], uid)
        if action in ("disable", "remove", "reset"):
            current_app.extensions["training_service"].request_stop(uid)
        flash(actions[action] + "成功")
    except sqlite3.IntegrityError:
        flash("这个账号已被使用")
    except ValueError as exc:
        flash(str(exc))
    return redirect("/admin/users")
