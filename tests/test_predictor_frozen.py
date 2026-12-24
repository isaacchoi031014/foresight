"""The predictor was fixed before testing it on other people's records.

The fingerprint (SHA-256) is of the file tagged predictor-v1. It is stored here
so that the check also works in a copy without the Git history.
"""

import hashlib
from pathlib import Path

import foresight.predictor

PREDICTOR_V1_SHA256 = "7c4bb32498e5eb46feb3fc840c663e0e530f892afe288b35949a3bf890cfce96"


def test_the_predictor_is_byte_identical_to_predictor_v1():
    content = Path(foresight.predictor.__file__).read_bytes()
    assert hashlib.sha256(content).hexdigest() == PREDICTOR_V1_SHA256
