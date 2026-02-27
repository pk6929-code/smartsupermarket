import json
import os
import re
import sqlite3
import uuid
from datetime import datetime
from functools import wraps
from io import BytesIO

import qrcode
from barcode import Code128
from barcode.writer import ImageWriter
from flask import (
    Flask,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from PIL import Image
from werkzeug.security import check_password_hash, generate_password_hash

try:
    from pyzbar.pyzbar import decode as pyzbar_decode
except Exception:  # pragma: no cover
    pyzbar_decode = None

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "database.db")
BARCODE_DIR = os.path.join(BASE_DIR, "static", "barcodes")
QR_DIR = os.path.join(BASE_DIR, "static", "qr_codes")

app = Flask(__name__)
app.config["SECRET_KEY"] = "replace-this-with-a-secure-secret-key"


@app.template_filter("inr")
def inr_currency(value):
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        numeric = 0.0
    return f"\u20b9{numeric:,.2f}"


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(exception):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def login_required(view_func):
    @wraps(view_func)
    def wrapped_view(*args, **kwargs):
        if not session.get("user_id"):
            flash("Please login to continue.", "warning")
            return redirect(url_for("login"))
        return view_func(*args, **kwargs)

    return wrapped_view


def init_db():
    os.makedirs(BARCODE_DIR, exist_ok=True)
    os.makedirs(QR_DIR, exist_ok=True)

    db = get_db()
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS Users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS Products (
            product_id TEXT PRIMARY KEY,
            product_name TEXT NOT NULL,
            price REAL NOT NULL,
            stock_quantity INTEGER NOT NULL,
            barcode_path TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS Bills (
            bill_id TEXT PRIMARY KEY,
            total_amount REAL NOT NULL,
            gst REAL NOT NULL,
            discount REAL NOT NULL,
            final_total REAL NOT NULL,
            date_time TEXT NOT NULL,
            qr_path TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS Bill_Items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            bill_id TEXT NOT NULL,
            product_id TEXT NOT NULL,
            product_name TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            price REAL NOT NULL,
            subtotal REAL NOT NULL,
            FOREIGN KEY (bill_id) REFERENCES Bills(bill_id)
        );
        """
    )
    db.commit()


def generate_barcode_for_product(product):
    payload = json.dumps(
        {
            "product_id": product["product_id"],
            "product_name": product["product_name"],
            "price": product["price"],
        },
        separators=(",", ":"),
    )
    file_name = f"{product['product_id']}"
    full_path_without_ext = os.path.join(BARCODE_DIR, file_name)

    barcode = Code128(payload, writer=ImageWriter())
    writer_options = {
        "module_width": 0.35,
        "module_height": 24,
        "quiet_zone": 6.5,
        "font_size": 10,
        "text_distance": 6,
        "dpi": 300,
    }
    generated_path = barcode.save(full_path_without_ext, options=writer_options)

    relative_path = os.path.relpath(generated_path, BASE_DIR).replace("\\", "/")
    return relative_path


def get_products():
    db = get_db()
    return db.execute(
        "SELECT product_id, product_name, price, stock_quantity, barcode_path FROM Products ORDER BY product_name"
    ).fetchall()


def extract_product_id_from_scan(scanned_text):
    raw = (scanned_text or "").strip()
    if not raw:
        return ""

    try:
        payload = json.loads(raw)
        product_id = str(payload.get("product_id", "")).strip()
        if product_id:
            return product_id.upper()
    except (json.JSONDecodeError, TypeError, ValueError):
        pass

    # Common fallback: scanner returns dict-like text with single quotes.
    normalized = raw.replace("'", "\"")
    try:
        payload = json.loads(normalized)
        product_id = str(payload.get("product_id", "")).strip()
        if product_id:
            return product_id.upper()
    except (json.JSONDecodeError, TypeError, ValueError):
        pass

    # Find product_id in arbitrary text payload.
    match = re.search(r"product_id\\s*[:=]\\s*[\"']?([A-Za-z0-9]{6,16})", raw, flags=re.IGNORECASE)
    if match:
        return match.group(1).strip().upper()

    # Fallback: product_id is 8-char hex in this app.
    token = raw.upper().strip()
    if len(token) == 8 and all(ch in "0123456789ABCDEF" for ch in token):
        return token

    # Last fallback: extract any 8-char hex token from scan text.
    token_match = re.search(r"\b([A-Fa-f0-9]{8})\b", raw)
    if token_match:
        return token_match.group(1).upper()

    return ""


def get_cart():
    return session.setdefault("cart", {})


def add_product_to_cart_internal(product_id, quantity):
    db = get_db()
    product = db.execute(
        "SELECT product_id, product_name, stock_quantity FROM Products WHERE product_id = ?",
        (product_id,),
    ).fetchone()

    if not product:
        return False, "Invalid product selected.", "danger"

    cart = get_cart()
    existing_qty = int(cart.get(product_id, 0))
    new_qty = existing_qty + quantity

    if new_qty > product["stock_quantity"]:
        return (
            False,
            f"Only {product['stock_quantity']} units available for {product['product_name']}.",
            "warning",
        )

    cart[product_id] = new_qty
    session["cart"] = cart
    session.modified = True
    return True, "Product added to cart.", "success"


def cart_details():
    db = get_db()
    cart = get_cart()
    if not cart:
        return [], 0.0, 0

    product_ids = list(cart.keys())
    placeholders = ",".join(["?"] * len(product_ids))
    rows = db.execute(
        f"SELECT product_id, product_name, price, stock_quantity FROM Products WHERE product_id IN ({placeholders})",
        product_ids,
    ).fetchall()

    product_map = {row["product_id"]: row for row in rows}
    items = []
    subtotal = 0.0
    total_items = 0

    for product_id, quantity in cart.items():
        if product_id not in product_map:
            continue
        product = product_map[product_id]
        line_total = product["price"] * int(quantity)
        subtotal += line_total
        total_items += int(quantity)
        items.append(
            {
                "product_id": product_id,
                "product_name": product["product_name"],
                "price": product["price"],
                "quantity": int(quantity),
                "line_total": line_total,
                "stock_quantity": product["stock_quantity"],
            }
        )

    return items, subtotal, total_items


@app.route("/")
def index():
    if session.get("user_id"):
        return redirect(url_for("dashboard"))
    return redirect(url_for("login"))


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        if not username or not password:
            flash("Username and password are required.", "danger")
            return render_template("register.html")

        db = get_db()
        exists = db.execute("SELECT id FROM Users WHERE username = ?", (username,)).fetchone()
        if exists:
            flash("Username already exists.", "warning")
            return render_template("register.html")

        db.execute(
            "INSERT INTO Users (username, password) VALUES (?, ?)",
            (username, generate_password_hash(password)),
        )
        db.commit()
        flash("Registration successful. Please login.", "success")
        return redirect(url_for("login"))

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        db = get_db()
        user = db.execute("SELECT * FROM Users WHERE username = ?", (username,)).fetchone()

        if user and check_password_hash(user["password"], password):
            session.clear()
            session["user_id"] = user["id"]
            session["username"] = user["username"]
            session["cart"] = {}
            flash("Login successful.", "success")
            return redirect(url_for("dashboard"))

        flash("Invalid credentials.", "danger")

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("login"))


@app.route("/dashboard")
@login_required
def dashboard():
    created_product = None
    created_id = request.args.get("created", "").strip()
    if created_id:
        created_product = get_db().execute(
            """
            SELECT product_id, product_name, price, stock_quantity, barcode_path
            FROM Products
            WHERE product_id = ?
            """,
            (created_id,),
        ).fetchone()
    total_products = get_db().execute("SELECT COUNT(*) AS total FROM Products").fetchone()["total"]
    return render_template(
        "dashboard.html",
        created_product=created_product,
        total_products=total_products,
    )


@app.route("/create_product_barcode", methods=["POST"])
@login_required
def create_product_barcode():
    product_name = request.form.get("product_name", "").strip()
    price_text = request.form.get("price", "").strip()
    stock_text = request.form.get("stock_quantity", "").strip()

    if not product_name:
        flash("Product name is required.", "warning")
        return redirect(url_for("dashboard"))

    try:
        price = float(price_text)
        if price <= 0:
            raise ValueError
    except ValueError:
        flash("Price must be a positive number.", "danger")
        return redirect(url_for("dashboard"))

    try:
        stock_quantity = int(stock_text)
        if stock_quantity < 0:
            raise ValueError
    except ValueError:
        flash("Stock quantity must be a non-negative integer.", "danger")
        return redirect(url_for("dashboard"))

    db = get_db()
    product_id = uuid.uuid4().hex[:8].upper()
    while db.execute("SELECT 1 FROM Products WHERE product_id = ?", (product_id,)).fetchone():
        product_id = uuid.uuid4().hex[:8].upper()

    product_record = {
        "product_id": product_id,
        "product_name": product_name,
        "price": price,
    }
    barcode_path = generate_barcode_for_product(product_record)

    db.execute(
        """
        INSERT INTO Products (product_id, product_name, price, stock_quantity, barcode_path)
        VALUES (?, ?, ?, ?, ?)
        """,
        (product_id, product_name, round(price, 2), stock_quantity, barcode_path),
    )
    db.commit()
    flash(f"Barcode generated for product ID {product_id}.", "success")
    return redirect(url_for("dashboard", created=product_id))


@app.route("/billing")
@login_required
def billing():
    products = get_products()
    cart_items, subtotal, total_items = cart_details()
    gst = subtotal * 0.05
    discount = 0.0
    final_total = max(subtotal + gst - discount, 0)
    return render_template(
        "billing.html",
        products=products,
        cart_items=cart_items,
        subtotal=subtotal,
        gst=gst,
        discount=discount,
        final_total=final_total,
        total_items=total_items,
    )


@app.route("/add_to_cart", methods=["POST"])
@login_required
def add_to_cart():
    product_id = request.form.get("product_id", "").strip()
    quantity_text = request.form.get("quantity", "1").strip()
    auto_scan = request.form.get("auto_scan", "0").strip() == "1"
    scanned_value = request.form.get("scanned_value", "").strip()

    if auto_scan:
        scanned_id = extract_product_id_from_scan(scanned_value)
        if scanned_id:
            product_id = scanned_id
        elif scanned_value:
            flash("Scanned barcode was read but product ID could not be parsed.", "warning")

    if not product_id:
        flash("Please select a product.", "warning")
        return redirect(url_for("billing"))

    try:
        quantity = int(quantity_text)
        if quantity <= 0:
            raise ValueError
    except ValueError:
        flash("Quantity must be a positive integer.", "danger")
        return redirect(url_for("billing"))

    ok, message, category = add_product_to_cart_internal(product_id, quantity)
    flash(message, category)
    if not ok:
        return redirect(url_for("billing"))

    target = url_for("billing")
    if auto_scan:
        target = f"{target}#cartSection"
    return redirect(target)


@app.route("/scan_barcode_image", methods=["POST"])
@login_required
def scan_barcode_image():
    if pyzbar_decode is None:
        flash("Image scanning requires zbar runtime. On macOS run: brew install zbar", "warning")
        return redirect(url_for("billing"))

    image_file = request.files.get("barcode_image")
    if not image_file or not image_file.filename:
        flash("Please upload a barcode image.", "warning")
        return redirect(url_for("billing"))

    try:
        image = Image.open(BytesIO(image_file.read()))
        decoded = pyzbar_decode(image)
    except Exception:
        flash("Unable to read image. Please upload a clear barcode image.", "danger")
        return redirect(url_for("billing"))

    if not decoded:
        flash("No barcode detected in image. Try a clearer or closer image.", "warning")
        return redirect(url_for("billing"))

    raw_value = decoded[0].data.decode("utf-8", errors="ignore").strip()
    product_id = extract_product_id_from_scan(raw_value)
    if not product_id:
        flash("Barcode content is invalid for this product catalog.", "danger")
        return redirect(url_for("billing"))

    ok, message, category = add_product_to_cart_internal(product_id, 1)
    flash(message, category)
    target = url_for("billing")
    if ok:
        target = f"{target}#cartSection"
    return redirect(target)


@app.route("/remove_from_cart/<product_id>")
@login_required
def remove_from_cart(product_id):
    cart = get_cart()
    if product_id in cart:
        cart.pop(product_id)
        session["cart"] = cart
        session.modified = True
        flash("Item removed from cart.", "info")
    return redirect(url_for("billing"))


@app.route("/generate_bill", methods=["POST"])
@login_required
def generate_bill():
    discount_text = request.form.get("discount", "0").strip()
    try:
        discount = float(discount_text) if discount_text else 0.0
        if discount < 0:
            raise ValueError
    except ValueError:
        flash("Discount must be a valid non-negative number.", "danger")
        return redirect(url_for("billing"))

    cart_items, subtotal, total_items = cart_details()
    if not cart_items:
        flash("Cart is empty.", "warning")
        return redirect(url_for("billing"))

    gst = round(subtotal * 0.05, 2)
    final_total = round(max(subtotal + gst - discount, 0.0), 2)
    bill_id = f"BILL{datetime.now().strftime('%Y%m%d%H%M%S')}{uuid.uuid4().hex[:4].upper()}"
    date_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    qr_payload = {
        "bill_id": bill_id,
        "total_items": total_items,
        "final_total": final_total,
        "date_time": date_time,
    }

    qr_image = qrcode.make(json.dumps(qr_payload, separators=(",", ":")))
    qr_file_name = f"{bill_id}.png"
    qr_full_path = os.path.join(QR_DIR, qr_file_name)
    qr_image.save(qr_full_path)
    qr_relative = os.path.relpath(qr_full_path, BASE_DIR).replace("\\", "/")

    db = get_db()
    try:
        db.execute(
            """
            INSERT INTO Bills (bill_id, total_amount, gst, discount, final_total, date_time, qr_path)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (bill_id, round(subtotal, 2), gst, round(discount, 2), final_total, date_time, qr_relative),
        )

        for item in cart_items:
            db.execute(
                """
                INSERT INTO Bill_Items (bill_id, product_id, product_name, quantity, price, subtotal)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    bill_id,
                    item["product_id"],
                    item["product_name"],
                    item["quantity"],
                    item["price"],
                    round(item["line_total"], 2),
                ),
            )
            db.execute(
                """
                UPDATE Products
                SET stock_quantity = stock_quantity - ?
                WHERE product_id = ?
                """,
                (item["quantity"], item["product_id"]),
            )

        db.commit()
    except sqlite3.Error:
        db.rollback()
        flash("Failed to generate bill due to a database error.", "danger")
        return redirect(url_for("billing"))

    session["cart"] = {}
    session.modified = True
    flash("Bill generated successfully.", "success")
    return redirect(url_for("view_bill", bill_id=bill_id))


@app.route("/bill/<bill_id>")
@login_required
def view_bill(bill_id):
    db = get_db()
    bill = db.execute("SELECT * FROM Bills WHERE bill_id = ?", (bill_id,)).fetchone()
    if not bill:
        flash("Bill not found.", "warning")
        return redirect(url_for("history"))

    items = db.execute(
        "SELECT product_id, product_name, quantity, price, subtotal FROM Bill_Items WHERE bill_id = ?",
        (bill_id,),
    ).fetchall()

    return render_template("view_bill.html", bill=bill, items=items)


@app.route("/history")
@login_required
def history():
    bill_id_query = request.args.get("bill_id", "").strip()
    date_query = request.args.get("date", "").strip()

    query = "SELECT * FROM Bills WHERE 1=1"
    params = []

    if bill_id_query:
        query += " AND bill_id LIKE ?"
        params.append(f"%{bill_id_query}%")

    if date_query:
        query += " AND date_time LIKE ?"
        params.append(f"{date_query}%")

    query += " ORDER BY date_time DESC"

    bills = get_db().execute(query, tuple(params)).fetchall()
    return render_template(
        "history.html",
        bills=bills,
        bill_id_query=bill_id_query,
        date_query=date_query,
    )


with app.app_context():
    init_db()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5001))
    app.run(host="0.0.0.0", port=port, debug=True)
