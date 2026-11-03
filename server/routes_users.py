"""People who can sign in: the Users screen (administrator only) and the account screen where anyone changes their own password.

The administrator account is never touched from here. Read-only (RM / DC) accounts are created in bulk, given a one-time
temporary password, and must choose their own at first sign-in.
"""
from flask import flash, make_response, redirect, render_template, request, session, url_for

import users
from db import get_connection
from routes import login_required, read_access_required, ui_bp


def _no_store(body):
    resp = make_response(body)
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["Pragma"] = "no-cache"
    return resp


def _page(conn, **extra):
    return _no_store(render_template("users.html", people=users.list_users(conn), titles=users.TITLES, max_bulk=users.MAX_BULK, **extra))


@ui_bp.route("/users")
@login_required
def users_page():
    with get_connection() as conn:
        return _page(conn)


@ui_bp.route("/users/add", methods=["POST"])
@login_required
def users_add():
    with get_connection() as conn:
        try:
            result = users.create_many(conn, session.get("admin_login"), request.form.get("people", ""))
            conn.commit()
        except users.UserError as err:
            conn.rollback()
            flash(str(err))
            return redirect(url_for("ui.users_page"))
        return _page(conn, result=result)           # shown once, here: the temporary passwords are not stored anywhere readable


@ui_bp.route("/users/action", methods=["POST"])
@login_required
def users_action():
    action, login_id = request.form.get("action", ""), request.form.get("login_id", "")
    actor = session.get("admin_login")
    with get_connection() as conn:
        try:
            if action == "reset":
                pw = users.reset_viewer(conn, actor, login_id)
                conn.commit()
                return _page(conn, result={"created": [], "skipped": [], "reset": {"login": login_id, "password": pw}})
            if action in ("disable", "enable"):
                users.set_active(conn, actor, login_id, action == "enable")
                flash("%s: %s" % ("Switched on" if action == "enable" else "Switched off", login_id))
            elif action == "delete":
                users.delete_viewer(conn, actor, login_id)
                flash("Removed: %s" % login_id)
            else:
                flash("Unknown action.")
            conn.commit()
        except users.UserError as err:
            conn.rollback()
            flash(str(err))
    return redirect(url_for("ui.users_page"))


@ui_bp.route("/account/password", methods=["GET", "POST"])
@read_access_required
def account_password():
    forced = False
    with get_connection() as conn:
        me = users.get(conn, session.get("admin_login"))
        forced = bool(me and me["must_change_password"])
        if request.method == "POST":
            try:
                users.change_own_password(conn, session.get("admin_login"), request.form.get("current", ""),
                                          request.form.get("new", ""), request.form.get("confirm", ""))
                conn.commit()
                flash("Your password was changed.")
                return redirect(url_for("ui.fleet"))
            except users.UserError as err:
                conn.rollback()
                flash(str(err))
    return _no_store(render_template("account_password.html", forced=forced, me=me))
