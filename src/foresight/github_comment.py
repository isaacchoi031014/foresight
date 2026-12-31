"""Keeps one comment with the report on a pull request, through GitHub's REST API.

github_artifact.py sends its requests through this module too.

The comment is found by a hidden marker with the configuration's name, and only
if github-actions[bot] wrote it, which is the author of a workflow's own token. The token is sent to the configured API address
alone, so redirects are refused, and no message holds it.
"""

import hashlib
import http.client
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from foresight.redact import without_secrets

DEFAULT_API = "https://api.github.com"
BOT = "github-actions[bot]"  # The author of what a workflow's own token writes.
BODY_LIMIT = 65_536  # Characters of one comment.
TIME_LIMIT = 30  # Seconds for one connection attempt or read.
ATTEMPTS = 3
PAGE = 100
MAX_PAGES = 50
MAX_ANSWER_BYTES = 20_000_000
MAX_WAIT = 60  # Seconds, however long GitHub asks to wait.
_REPOSITORY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*/[A-Za-z0-9._-]+")
_COMMIT = re.compile(r"[0-9a-f]{40}")
_REPORTED = re.compile(r"<!-- foresight-commit: ([0-9a-f]{40}) run: (\d+) -->")


class GitHubUnavailable(RuntimeError):
    """GitHub could not be reached or could not answer. A later run may succeed."""


def pull_request_seed(repository: str, number: int) -> int:
    """The seed of a pull request, so that every new commit is measured on the same jobs."""
    text = f"{repository.lower()}#{number}"  # GitHub ignores the case of names.
    return int(hashlib.sha256(text.encode()).hexdigest()[:8], 16)


def publish(
    report: str,
    *,
    name: str,
    repository: str,
    number: int,
    commit: str,
    run_id: int,
    token: str,
    api: str = DEFAULT_API,
    sleep=time.sleep,
) -> str:
    """Create or update the comment. Return "created", "updated" or "skipped".

    name is the configuration's. run_id is the workflow run's id, which grows with
    every new run and stays when a run is repeated: a comment from a later run on
    another commit is left as it is.
    """
    if not _REPOSITORY.fullmatch(repository) or repository.endswith(("/.", "/..")):
        raise ValueError("The repository must be given as owner/name.")
    if number < 1 or run_id < 1:
        raise ValueError("The pull request number and the run id must be above zero.")
    if not _COMMIT.fullmatch(commit):
        raise ValueError("The commit must be a full 40-character hash.")
    api = api_address(api)
    token = clean_token(token)
    send = sender(api, token, sleep, permission="pull-requests: write")
    repository_url = f"{api}/repos/{repository}"
    mark = marker(name)

    found = []
    for page in range(1, MAX_PAGES + 1):
        comments, more = send(
            "GET", f"{repository_url}/issues/{number}/comments?per_page={PAGE}&page={page}"
        )
        if not isinstance(comments, list):
            raise GitHubUnavailable("GitHub did not answer with a list of comments.")
        found += [
            one for one in comments
            if (one.get("user") or {}).get("login") == BOT
            and (one.get("body") or "").replace("\r\n", "\n").startswith(mark + "\n")
        ]  # fmt: skip
        if not more:
            break
    else:
        # Creating one now could add a second comment on every run.
        raise ValueError(f"The pull request has more than {PAGE * MAX_PAGES} comments.")

    latest = max(found, key=lambda one: _reported(one)[1], default=None)
    reported_commit, reported_run = _reported(latest) if latest else ("", 0)
    if reported_run > run_id and reported_commit != commit:
        return "skipped"
    # The higher id stays, so that a run older than it cannot take over afterwards.
    text = body(report.replace(token, "[token]"), name, commit, max(run_id, reported_run))
    if latest is None:
        send("POST", f"{repository_url}/issues/{number}/comments", {"body": text})
        return "created"
    send("PATCH", f"{repository_url}/issues/comments/{int(latest['id'])}", {"body": text})
    return "updated"


def marker(name: str) -> str:
    return f"<!-- foresight-report --><!-- config: {name} -->"


def body(report: str, name: str, commit: str, run_id: int) -> str:
    """Add the hidden lines and the measured commit, within GitHub's limit.

    A report that is too long is not cut in the middle, which could break its
    Markdown: only its first line, the result, and the warnings directly below
    it are kept.
    """
    head = f"{marker(name)}\n<!-- foresight-commit: {commit} run: {run_id} -->\n"
    foot = f"\nMeasured commit: `{commit}`\n"
    report = without_secrets(report).strip() + "\n"
    text = head + report + foot
    if len(text) <= BODY_LIMIT:
        return text
    note = ("\nThe rest of the report is too long for a comment. It is in the log of the "
            "workflow run.\n")  # fmt: skip
    lines = report.split("\n")
    kept = 1
    while kept < len(lines) and (not lines[kept] or lines[kept].startswith(">")):
        kept += 1
    first = "\n".join(lines[:kept]).rstrip() + "\n"
    if len(head + first + note + foot) > BODY_LIMIT:
        first = ""
    return head + first + note + foot


def _reported(comment: dict) -> tuple[str, int]:
    """Return the commit and run number that a comment reports."""
    # Only the line that Foresight wrote itself, directly after the marker.
    lines = (comment.get("body") or "").split("\n", 2)
    found = _REPORTED.fullmatch(lines[1].strip()) if len(lines) > 1 else None
    return (found[1], int(found[2])) if found else ("", -1)


def clean_token(token: str) -> str:
    """Refuse an unusable token here, because the library's own error would show it."""
    token = token.strip()
    if not token or not token.isascii() or not token.isprintable() or " " in token:
        raise ValueError("GITHUB_TOKEN is missing or is not a token.")
    return token


def api_address(api: str) -> str:
    parts = urllib.parse.urlsplit(api)
    local = parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost")
    if not (parts.scheme == "https" or local) or not parts.hostname or "@" in parts.netloc:
        raise ValueError("GITHUB_API_URL must be an https address without a name or password.")
    return api.rstrip("/")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None  # The library then raises the 3xx answer as an error.


def opener_for(address: str) -> urllib.request.OpenerDirector:
    """An opener that follows no redirect."""
    handlers = [_NoRedirect()]
    if address.startswith("http:"):  # This computer only: a proxy would see the request.
        handlers.append(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers)


def sender(api: str, token: str, sleep, *, permission: str):
    """Return a function that sends requests with the token to the API address."""
    opener = opener_for(api)

    def send(
        method: str, url: str, content: dict | None = None, *, redirect: bool = False
    ) -> tuple[object, bool]:
        """Return the answer, and whether there is a further page.

        With redirect, the answer must be a redirect, and its address is returned
        instead. It is not followed here, so the token does not go there.
        """
        data = None if content is None else json.dumps(content).encode()
        # A repeated POST could create a second comment. The others change nothing twice.
        attempts = 1 if method == "POST" else ATTEMPTS
        for attempt in range(1, attempts + 1):
            request = urllib.request.Request(url, data=data, method=method, headers={
                "Accept": "application/vnd.github+json",
                "Content-Type": "application/json",
                "User-Agent": "foresight",
                "X-GitHub-Api-Version": "2022-11-28",
            })  # fmt: skip
            request.add_unredirected_header("Authorization", f"Bearer {token}")
            wait = 2 ** (attempt - 1)
            try:
                with opener.open(request, timeout=TIME_LIMIT) as answer:
                    if redirect:
                        raise GitHubUnavailable(f"GitHub did not answer {method} with a redirect.")
                    found = json.loads(answer.read(MAX_ANSWER_BYTES))
                    return found, 'rel="next"' in (answer.headers.get("Link") or "")
            except urllib.error.HTTPError as error:
                with error:
                    if redirect and error.code in (301, 302, 303, 307, 308):
                        return error.headers.get("Location") or "", False
                    limited = error.code == 429 or error.code == 403 and (
                        error.headers.get("Retry-After") is not None
                        or error.headers.get("X-RateLimit-Remaining") == "0"
                    )
                    if not limited and error.code < 500:
                        raise ValueError(_refusal(method, error, token, permission)) from None
                    asked = error.headers.get("Retry-After") or ""
                    if asked.isdigit():
                        wait = min(int(asked), MAX_WAIT)
                    problem = f"GitHub answered {error.code} to {method}"
            except (OSError, http.client.HTTPException, ValueError) as error:
                problem = f"{method} failed ({type(error).__name__})"
            if attempt < attempts:
                sleep(wait)
        raise GitHubUnavailable(f"{problem}, after {attempts} attempt(s).")

    return send


def _refusal(method: str, error: urllib.error.HTTPError, token: str, permission: str) -> str:
    if 300 <= error.code < 400:
        return (f"GitHub answered {method} with a redirect ({error.code}), which is not followed, "
                "so that the token goes nowhere else. Check GITHUB_API_URL and the repository.")  # fmt: skip
    try:
        said = str(json.loads(error.read(10_000))["message"])
    except Exception:
        said = ""
    said = " ".join(said.replace(token, "[token]").split())[:200]
    hint = ""
    if error.code in (401, 403, 404):
        hint = f" Check the token and that the workflow has the permission {permission}."
    return f"GitHub refused {method} ({error.code}: {said}).{hint}"
