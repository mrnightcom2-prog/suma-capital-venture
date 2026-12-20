import os, sqlite3, secrets, hmac
# ... existing code ...
@app.route("/member/password", methods=["POST"])
@member_required
def change_password():
# ... existing code ...
    return redirect(url_for("member_dashboard"))

@app.route("/checkout")
@app.route("/checkout/<int:item_id>")
def checkout(item_id=None):
    # Default item details if no specific listing ID is opened
    p = ("Investment Plan", "Crypto Investment", "Suma Capital Venture", "$0.00")
    if item_id is not None:
        with db() as con:
            item = con.execute(
                "SELECT title, description, price FROM listings WHERE id=? AND published=1",
                (item_id,),
            ).fetchone()
        if item:
            p = (item["title"], item["description"], "Crypto Investment", item["price"] or "$0.00")
    return render_template("checkout.html", p=p)

@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
# ... existing code ...
