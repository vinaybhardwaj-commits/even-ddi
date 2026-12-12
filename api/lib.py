"""Library entry: the same Service the HTTP server uses, with no server, network or keys.

open_checker() reuses api.serve.load_service (table loading, pin and checksum refusal, warm-up).
Checker.check(request) returns exactly the body POST /v1/check would send for the same request.
"""
import json

from .core import Service
from .serve import NoPin, _cleanup, load_service


class TableRefused(Exception):
    """The table was refused (bad/missing pin, checksum mismatch, unreadable table). Message is one line."""


class Checker:
    def __init__(self, service):
        self.service = service

    def check_bytes(self, raw):
        """Raw JSON request bytes -> (http_status, body_dict). Same call the HTTP handler makes."""
        status, body, _info = self.service.check(raw)
        return status, body

    def check_status(self, request):
        """request dict -> (http_status, body_dict)."""
        try:
            raw = json.dumps(request).encode("utf-8")
        except (TypeError, ValueError):
            raw = b"\xff"  # not serialisable as JSON: let the service answer 400 exactly as for bad JSON
        return self.check_bytes(raw)

    def check(self, request):
        """request dict -> response body dict (errors are dicts with an 'error' key; use check_status for the code)."""
        return self.check_status(request)[1]

    def close(self):
        _cleanup()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def open_checker(table_path, expect_content_sha256=None, expect_file_sha256=None, no_pin=False,
                 v4_path=None, v4_expect_content_sha256=None, v5_path=None, v5_expect_content_sha256=None,
                 v6_path=None, v6_expect_content_sha256=None, dr_path=None, dr_expect_content_sha256=None,
                 overlay_path=None, overlay_expect_content_sha256=None,
                 client_catalogue_path=None, client_catalogue_expect_sha256=None):
    """Open a table folder or .ddipack. Raises TableRefused on any refusal (same rules as api.serve:
    a pin is required unless no_pin=True, staging only; env DDI_TABLE_CONTENT_SHA256 / DDI_TABLE_FILE_SHA256 also pin).
    v4_path / v4_expect_content_sha256 (env DDI_V4_PACK / DDI_V4_CONTENT_SHA256): the V4 data pack, same rules.
    v5_path / v5_expect_content_sha256 (env DDI_V5_PACK / DDI_V5_CONTENT_SHA256): the V5 data pack, same rules.
    v6_path / v6_expect_content_sha256 (env DDI_V6_PACK / DDI_V6_CONTENT_SHA256): the V6 data pack, same rules.
    dr_path / dr_expect_content_sha256 (env DDI_DR_PACK / DDI_DR_CONTENT_SHA256): the optional Data Requisite pack (monograph and search).
    overlay_path / overlay_expect_content_sha256 (env DDI_DR_OVERLAY / DDI_DR_OVERLAY_CONTENT_SHA256): the optional DR overlay pack (V7 ddi), same rules.
    client_catalogue_path / client_catalogue_expect_sha256 (env DDI_CLIENT_CATALOGUE / DDI_CLIENT_CATALOGUE_SHA256): the optional client catalogue map (7.0.2); the pin is the sha256 of the file."""
    try:
        svc = load_service(table_path, expect_content_sha256, expect_file_sha256, no_pin,
                           v4_path, v4_expect_content_sha256, v5_path, v5_expect_content_sha256,
                           v6_path, v6_expect_content_sha256, dr_path, dr_expect_content_sha256,
                           overlay_path, overlay_expect_content_sha256, client_catalogue_path, client_catalogue_expect_sha256)
    except NoPin as e:
        raise TableRefused(str(e)) from None
    except Exception as e:
        raise TableRefused("%s: %s" % (type(e).__name__, e)) from None
    return Checker(svc)
