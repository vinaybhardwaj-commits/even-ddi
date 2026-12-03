"""ddi-check --table T [--expect-content-sha256 X] [request.json | -]
Prints the JSON response. Exit 0 on 200, 2 on a 4xx request error (JSON still printed), 3 on table refusal,
1 on any other failure (5xx)."""
import argparse
import json
import sys

from api.lib import TableRefused, open_checker


def main(argv=None):
    ap = argparse.ArgumentParser(prog="ddi-check")
    ap.add_argument("--table", required=True, help="table folder or .ddipack file")
    ap.add_argument("--expect-content-sha256", default=None)
    ap.add_argument("--expect-file-sha256", default=None)
    ap.add_argument("--no-pin-i-know", action="store_true", help="no table pin (staging only)")
    ap.add_argument("request", nargs="?", default="-", help="request JSON file, or - for stdin (default)")
    a = ap.parse_args(argv)
    try:
        checker = open_checker(a.table, a.expect_content_sha256, a.expect_file_sha256, a.no_pin_i_know)
    except TableRefused as e:
        print("refused: %s" % e, file=sys.stderr)
        return 3
    try:
        raw = sys.stdin.buffer.read() if a.request == "-" else open(a.request, "rb").read()
    except OSError as e:
        print("cannot read request: %s" % (e.strerror or "error"), file=sys.stderr)
        checker.close()
        return 1
    try:
        status, body = checker.check_bytes(raw)
    finally:
        checker.close()
    sys.stdout.write(json.dumps(body, sort_keys=True, ensure_ascii=False) + "\n")
    return 0 if status == 200 else (2 if 400 <= status < 500 else 1)


if __name__ == "__main__":
    sys.exit(main())
