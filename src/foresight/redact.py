"""Takes logins and the home folder out of text that others will read.

Use it before a text is cut to a length: a cut can remove the "@" that shows a login.
"""

import re
from pathlib import Path

WITH_LOGIN = re.compile(r"://[^/\s]*@")  # An address that holds a name or password.


def without_secrets(text: str) -> str:
    home = str(Path.home())
    if len(home) > 1:
        text = text.replace(home, "~")
    return WITH_LOGIN.sub("://", text)
