"""Serve one fixture application on loopback so it can be shown and tested by hand.

    python -m backend.tests.fixtures.serve shop                 healthy
    python -m backend.tests.fixtures.serve shop --planted       with every controlled defect it can carry

The applications know nothing about Requirements Studio and are synthetic: no real data, a made-up sign-in. Which
defects exist is decided here and in sites.py and is never given to the agent; it sees only the pages that are served.
"""

import argparse
import threading
import time
from http.server import ThreadingHTTPServer

from .sites import SITES, TODAY, handler

PORTS = {"shop": 8101, "register": 8102, "appointments": 8103}
#: The answer key for a demonstration. It is read by this module only.
PLANTED = {
    "shop": ("quantity_unbounded", "blank_name", "cart_total", "order_not_saved", "remove_noop", "wide_layout"),
    "register": ("blank_first_name", "age_floor", "duplicate_email", "delete_noop", "search_ignored"),
    "appointments": ("past_date", "double_booking", "cancel_noop"),
}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("kind", choices=sorted(SITES))
    parser.add_argument("--planted", action="store_true", help="serve it with its controlled defects")
    parser.add_argument("--port", type=int, help="loopback port (default: shop 8101, register 8102, appointments 8103)")
    parser.add_argument("--user", default="tester", help="sign-in name of the customer register")
    parser.add_argument("--secret", default="demo-fixture-secret", help="synthetic sign-in secret of the customer register")
    args = parser.parse_args(argv)
    site = SITES[args.kind](defects=PLANTED[args.kind] if args.planted else (), user=args.user, secret=args.secret)
    server = ThreadingHTTPServer(("127.0.0.1", args.port or PORTS[args.kind]), handler(site))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    print(f"{site.title}: {url}  ({'with controlled defects' if args.planted else 'healthy'}); reference date {TODAY}")
    if site.needs_login:
        print(f"Sign-in for the demonstration: {args.user} / {args.secret} (synthetic). Give the server the reference,\n"
              f"e.g. FUNCTIONAL_TESTS_CRED_CLIENTELE_USER={args.user} and FUNCTIONAL_TESTS_CRED_CLIENTELE_SECRET={args.secret}.")
    print("Press Ctrl+C to stop.")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
