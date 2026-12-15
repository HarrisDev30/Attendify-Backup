from __future__ import annotations

import os
import sys

_BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from app.api.auth import _email_matches_domains, _parse_allowed_domains
from app.api.institutions import _normalize_domains


def test_normalize_domains():
    assert _normalize_domains(None) is None
    assert _normalize_domains("   ") is None
    assert _normalize_domains("@CJC.EDU.PH, student.cjc.edu.ph ; cjc.edu.ph") == "cjc.edu.ph,student.cjc.edu.ph"


def test_parse_and_match_allowed_domains():
    assert _parse_allowed_domains(None) == []
    assert _email_matches_domains("anyone@gmail.com", None) is True
    assert _email_matches_domains("juan@cjc.edu.ph", "cjc.edu.ph,student.cjc.edu.ph") is True
    assert _email_matches_domains("JUAN@STUDENT.CJC.EDU.PH", "cjc.edu.ph,student.cjc.edu.ph") is True
    assert _email_matches_domains("intruder@gmail.com", "cjc.edu.ph") is False
    assert _email_matches_domains("fake@notcjc.edu.ph", "cjc.edu.ph") is False
