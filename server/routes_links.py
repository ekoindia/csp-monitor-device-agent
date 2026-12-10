"""Link / unlink a sub code to its main CSP (administrator only). Display only: it changes no agent, device or rule."""
from flask import flash, redirect, request, session, url_for

import csp_links
from db import get_connection
from routes import login_required, ui_bp


@ui_bp.route("/csp/<csp_id>/link", methods=["POST"])
@login_required
def csp_link_set(csp_id):
    actor = session.get("admin_login") or "admin"
    with get_connection() as conn:
        try:
            csp_links.set_link(conn, csp_id, request.form.get("parent", ""), actor)
            conn.commit()
            flash("Linked. This code now shows as a sub code of its main CSP.")
        except csp_links.LinkError as exc:
            flash(str(exc))
    return redirect(url_for("ui.csp_detail", csp_id=csp_id))


@ui_bp.route("/csp/<csp_id>/unlink", methods=["POST"])
@login_required
def csp_link_remove(csp_id):
    actor = session.get("admin_login") or "admin"
    with get_connection() as conn:
        csp_links.remove_link(conn, csp_id, actor)
        conn.commit()
    flash("The link was removed.")
    return redirect(url_for("ui.csp_detail", csp_id=csp_id))
