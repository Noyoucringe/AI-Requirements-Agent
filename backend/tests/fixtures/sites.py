"""Three structurally different web applications, served on loopback, that know nothing about Requirements Studio.

A shop (catalog, cart, checkout), a customer register (sign-in, registration form, search, pages, deletion) and an
appointment book (selects, dates, double booking). Each can carry controlled functional defects named by the harness
when it builds the server. Nothing here is visible to the agent except the pages it serves; the defect names exist only
in this module and the tests that call it.
"""

import html
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

TODAY = "2026-12-21"
PAGE = 5
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")


def page(title, nav, body, status="", alert=""):
    links = " ".join(f'<a href="{href}">{html.escape(text)}</a>' for text, href in nav)
    return (f"<!doctype html><html><head><meta name='viewport' content='width=device-width, initial-scale=1'><title>{html.escape(title)}</title></head><body>"
            f'<nav aria-label="Sections">{links}</nav><main><h1>{html.escape(title)}</h1>{body}'
            f'<p role="status">{html.escape(status)}</p><p role="alert">{html.escape(alert)}</p></main></body></html>')


class Site:
    """State and routes of one application. Subclasses implement ``get`` and ``post``."""

    title, nav, needs_login = "", (), False

    def __init__(self, defects=(), user=None, secret=None):
        self.defects, self.user, self.secret = set(defects), user, secret
        self.lock, self.sessions, self.requests = threading.Lock(), set(), []

    def has(self, defect):
        return defect in self.defects


def number(value, default=None):
    try:
        return int(str(value).strip())
    except ValueError:
        return default


class Shop(Site):
    title = "Fieldhouse Outfitters"
    nav = (("Catalog", "/"), ("Cart", "/cart"), ("Orders", "/orders"))
    PRODUCTS = {"p1": ("Trail shoes", 80), "p2": ("Rain jacket", 120), "p3": ("Water bottle", 15)}

    def __init__(self, **kw):
        super().__init__(**kw)
        self.cart, self.orders = {}, []

    def get(self, path, query, session, message=("", "")):
        status, alert = message
        if path == "/":
            rows = "".join(
                f'<li>{html.escape(name)} - ${price}<form method="post" action="/cart/add">'
                f'<input type="hidden" name="product" value="{pid}">'
                f'<label>Quantity <input name="quantity" type="number" value="1"></label>'
                f'<button>Add to cart</button></form></li>' for pid, (name, price) in self.PRODUCTS.items())
            return page(self.title, self.nav, f"<ul>{rows}</ul>", status, alert)
        if path == "/cart":
            lines = "".join(
                f'<li>{self.PRODUCTS[pid][0]} x {qty} = ${self.PRODUCTS[pid][1] * qty}'
                f'<form method="post" action="/cart/remove"><input type="hidden" name="product" value="{pid}">'
                f'<button>Remove</button></form></li>' for pid, qty in self.cart.items())
            amounts = [self.PRODUCTS[pid][1] * qty for pid, qty in self.cart.items()]
            total = sum(amounts[1:]) if self.has("cart_total") and len(amounts) > 1 else sum(amounts)
            body = f'<ul>{lines}</ul><p>Total: ${total}</p><a href="/checkout">Checkout</a>' if self.cart \
                else "<p>Your cart is empty.</p>"
            return page("Cart", self.nav, body, status, alert)
        if path == "/checkout":
            form = ('<form method="post" action="/checkout" aria-label="Checkout">'
                    '<label>Full name <input name="name" maxlength="60"></label>'
                    '<label>Email <input name="email"></label><button>Place order</button></form>')
            return page("Checkout", self.nav, form, status, alert)
        if path == "/orders":
            rows = "".join(f"<li>Order {n}: {html.escape(o['name'])} - ${o['total']}</li>"
                           for n, o in enumerate(self.orders, 1))
            return page("Orders", self.nav, f"<ul>{rows}</ul>", status, alert)
        return None

    def post(self, path, form, session):
        if path == "/cart/add":
            quantity = number(form.get("quantity"))
            product = form.get("product", "")
            if product not in self.PRODUCTS:
                return "/", ("", "Unknown product.")
            limit = 99 if self.has("quantity_unbounded") else 10
            if quantity is None or quantity < 1 or quantity > limit:
                return "/", ("", "Quantity must be between 1 and 10.")
            self.cart[product] = self.cart.get(product, 0) + quantity
            return "/cart", ("Added to cart.", "")
        if path == "/cart/remove":
            if not self.has("remove_noop"):
                self.cart.pop(form.get("product", ""), None)
            return "/cart", ("Item removed.", "")
        if path == "/checkout":
            name, email = form.get("name", "").strip(), form.get("email", "").strip()
            if not name and not self.has("blank_name"):
                return "/checkout", ("", "Full name is required.")
            if not EMAIL.match(email):
                return "/checkout", ("", "Enter a valid email address.")
            if not self.cart:
                return "/checkout", ("", "Your cart is empty.")
            total = sum(self.PRODUCTS[pid][1] * qty for pid, qty in self.cart.items())
            if not self.has("order_not_saved"):
                self.orders.append({"name": name, "total": total})
            self.cart = {}
            return "/orders", ("Order placed.", "")
        return None


class Register(Site):
    title = "Clientele"
    nav = (("Customers", "/customers"), ("Register customer", "/customers/new"), ("Sign out", "/logout"))
    needs_login = True

    def __init__(self, **kw):
        super().__init__(**kw)
        self.rows = [{"id": n, "first": first, "email": f"{first.lower()}@mail.example", "age": 30 + n}
                     for n, first in enumerate(("Ada", "Boris", "Chen", "Dalia", "Emre", "Farah", "Gus", "Hana"), 1)]
        self.next_id = 100

    def get(self, path, query, session, message=("", "")):
        status, alert = message
        if path == "/login":
            form = ('<form method="post" action="/login" aria-label="Sign in"><label>Username <input name="user"></label>'
                    '<label>Password <input name="secret" type="password"></label><button>Sign in</button></form>')
            return page("Sign in", (), form, status, alert)
        if path == "/customers":
            term = query.get("q", [""])[0].strip().lower()
            shown = [r for r in self.rows if term in r["first"].lower() or term in r["email"]] \
                if term and not self.has("search_ignored") else list(self.rows)
            number_ = max(1, number(query.get("page", ["1"])[0], 1))
            window = shown[(number_ - 1) * PAGE:number_ * PAGE]
            lines = "".join(
                f'<li>{html.escape(r["first"])} - {html.escape(r["email"])} - age {r["age"]}'
                f'<form method="post" action="/customers/{r["id"]}/delete"><button>Delete customer</button></form></li>'
                for r in window)
            more = f'<a href="/customers?page={number_ + 1}&q={term}">Next page</a>' if len(shown) > number_ * PAGE else ""
            search = ('<form method="get" action="/customers" aria-label="Search customers">'
                      f'<label>Search <input name="q" value="{html.escape(term)}"></label><button>Find</button></form>')
            return page("Customers", self.nav, f"{search}<ul>{lines}</ul>{more}", status, alert)
        if path == "/customers/new":
            form = ('<form method="post" action="/customers" aria-label="New customer">'
                    '<label>First name <input name="first" maxlength="40"></label>'
                    '<label>Email <input name="email"></label>'
                    '<label>Age <input name="age" type="number"></label><button>Register customer</button></form>')
            return page("Register customer", self.nav, form, status, alert)
        return None

    def post(self, path, form, session):
        if path == "/customers":
            first, email, age = form.get("first", "").strip(), form.get("email", "").strip(), number(form.get("age"))
            if not first and not self.has("blank_first_name"):
                return "/customers/new", ("", "First name is required.")
            if len(first) > 18 or (first and not first.replace(" ", "").replace("-", "").isalpha()):
                return "/customers/new", ("", "First name must be at most 18 letters.")
            if not EMAIL.match(email):
                return "/customers/new", ("", "Enter a valid email address.")
            floor = 17 if self.has("age_floor") else 18
            if age is None or age < floor or age > 99:
                return "/customers/new", ("", "Age must be between 18 and 99.")
            if any(r["email"] == email.lower() for r in self.rows) and not self.has("duplicate_email"):
                return "/customers/new", ("", "That email is already registered.")
            self.next_id += 1
            self.rows.append({"id": self.next_id, "first": first, "email": email.lower(), "age": age})
            return "/customers", ("Customer registered.", "")
        parts = path.strip("/").split("/")
        if len(parts) == 3 and parts[0] == "customers" and parts[2] == "delete":
            if not self.has("delete_noop"):
                self.rows = [r for r in self.rows if str(r["id"]) != parts[1]]
            return "/customers", ("Customer deleted.", "")
        return None


class Appointments(Site):
    title = "Clinic booking"
    nav = (("Book", "/"), ("Appointments", "/appointments"))
    SERVICES = ("Checkup", "Dental cleaning")
    TIMES = ("09:00", "10:00", "11:00")

    def __init__(self, **kw):
        super().__init__(**kw)
        self.booked = []

    def get(self, path, query, session, message=("", "")):
        status, alert = message
        if path == "/":
            services = "".join(f"<option>{s}</option>" for s in self.SERVICES)
            times = "".join(f"<option>{t}</option>" for t in self.TIMES)
            form = ('<form method="post" action="/book" aria-label="Book an appointment">'
                    f'<label>Service <select name="service"><option value="">Choose</option>{services}</select></label>'
                    '<label>Date <input name="day" type="date"></label>'
                    f'<label>Time <select name="time"><option value="">Choose</option>{times}</select></label>'
                    '<label>Patient name <input name="patient" maxlength="40"></label>'
                    '<button>Book appointment</button></form>')
            return page(self.title, self.nav, form, status, alert)
        if path == "/appointments":
            rows = "".join(
                f'<li>{a["day"]} {a["time"]} - {html.escape(a["service"])} - {html.escape(a["patient"])}'
                f'<form method="post" action="/appointments/{n}/cancel"><button>Cancel appointment</button></form></li>'
                for n, a in enumerate(self.booked))
            return page("Appointments", self.nav, f"<ul>{rows}</ul>", status, alert)
        return None

    def post(self, path, form, session):
        if path == "/book":
            service, day, time, patient = (form.get(k, "").strip() for k in ("service", "day", "time", "patient"))
            if not (service and day and time and patient):
                return "/", ("", "Service, date, time and patient name are required.")
            if day < TODAY and not self.has("past_date"):
                return "/", ("", "Choose a date that is not in the past.")
            if any(a["day"] == day and a["time"] == time for a in self.booked) and not self.has("double_booking"):
                return "/", ("", "That time is already booked.")
            self.booked.append({"day": day, "time": time, "service": service, "patient": patient})
            return "/appointments", ("Appointment booked.", "")
        parts = path.strip("/").split("/")
        if len(parts) == 3 and parts[0] == "appointments" and parts[2] == "cancel":
            if not self.has("cancel_noop") and parts[1].isdigit() and int(parts[1]) < len(self.booked):
                self.booked.pop(int(parts[1]))
            return "/appointments", ("Appointment cancelled.", "")
        return None


SITES = {"shop": Shop, "register": Register, "appointments": Appointments}


def handler(site):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def session(self):
            cookies = dict(c.strip().split("=", 1) for c in self.headers.get("Cookie", "").split(";") if "=" in c)
            return cookies.get("sid") if cookies.get("sid") in site.sessions else None

        def send(self, code, body="", headers=()):
            data = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            for key, value in headers:
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(data)

        def back(self, target, message, extra=()):
            site.flash = message
            self.send(303, "", [("Location", target), *extra])

        def do_GET(self):
            url = urlparse(self.path)
            with site.lock:
                site.requests.append(("GET", url.path))
                if url.path == "/logout":
                    return self.send(303, "", [("Location", "/login"), ("Set-Cookie", "sid=; Max-Age=0; Path=/")])
                if site.needs_login and url.path != "/login" and not self.session():
                    return self.send(303, "", [("Location", "/login")])
                if url.path == "/" and site.needs_login:
                    return self.send(303, "", [("Location", "/customers")])
                message, site.flash = getattr(site, "flash", ("", "")), ("", "")
                body = site.get(url.path, parse_qs(url.query), self.session(), message)
            if body and site.has("wide_layout"):  # a fixed-width page that only fits a large screen
                body = body.replace("</head>", "<style>main{width:700px}</style></head>", 1)
            self.send(200 if body else 404, body or page("Not found", site.nav, "<p>No such page.</p>"))

        def do_POST(self):
            url = urlparse(self.path)
            length = int(self.headers.get("Content-Length", 0))
            form = {k: v[0] for k, v in parse_qs(self.rfile.read(length).decode(), keep_blank_values=True).items()}
            with site.lock:
                site.requests.append(("POST", url.path))
                if url.path == "/login":
                    if form.get("user") == site.user and form.get("secret") == site.secret:
                        site.sessions.add("s1")
                        return self.back("/customers", ("", ""), [("Set-Cookie", "sid=s1; Path=/; HttpOnly")])
                    return self.back("/login", ("", "Sign-in failed."))
                if site.needs_login and not self.session():
                    return self.send(303, "", [("Location", "/login")])
                outcome = site.post(url.path, form, self.session())
            if outcome is None:
                return self.send(404, page("Not found", site.nav, "<p>No such action.</p>"))
            self.back(*outcome)

    return Handler


class Running:
    """A site on a free loopback port for the length of a ``with`` block."""

    def __init__(self, kind, defects=(), user=None, secret=None):
        self.site = SITES[kind](defects=defects, user=user, secret=secret)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler(self.site))
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
