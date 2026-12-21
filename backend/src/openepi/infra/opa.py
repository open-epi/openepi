# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Optional external access decisions from Open Policy Agent (OPA).

Without OPA, OpenEPI decides access by itself: roles decide what a principal may do and access
groups decide which sources it may see, enforced by the API and by Postgres row-level security.

With OPA configured, every authenticated API request also asks OPA. OPA can only take away:

* `allow: false` refuses the request (403);
* `roles` and `access_groups`, when present, narrow the principal's roles and groups for that
  request. Anything OPA names that the principal does not already have is ignored.

OpenEPI fails closed: if OPA cannot be reached, times out, or answers something unusable, the
request is refused (503). The API token is never sent to OPA.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from openepi import __version__

MAX_RESPONSE_BYTES = 1024 * 1024
MAX_REASON_CHARS = 200


class PolicyUnavailable(Exception):  # noqa: N818 - reads better at the call site
    """OPA gave no usable decision. The message is safe to show operators, not callers."""


@dataclass(frozen=True)
class OPAConfig:
    url: str  # e.g. http://opa:8181
    policy_path: str = "openepi/authz"
    timeout_seconds: float = 2.0
    token: str | None = None  # for OPA's bearer-token authentication

    def __repr__(self) -> str:  # never print the token
        return f"OPAConfig(url={self.url!r}, policy_path={self.policy_path!r})"


@dataclass(frozen=True)
class Decision:
    allow: bool
    roles: frozenset[str] | None = None  # None: OPA did not narrow roles
    access_groups: frozenset[str] | None = None  # ids or slugs; None: OPA did not narrow groups
    reason: str | None = None


class OPAClient:
    def __init__(self, config: OPAConfig) -> None:
        if not config.url.startswith(("http://", "https://")):
            raise ValueError("the OPA URL must start with http:// or https://")
        self.config = config
        self.endpoint = f"{config.url.rstrip('/')}/v1/data/{config.policy_path.strip('/')}"

    def decide(self, policy_input: dict[str, Any]) -> Decision:
        return parse_decision(self._post({"input": policy_input}))

    def _post(self, body: dict[str, Any]) -> Any:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": f"OpenEPI/{__version__}",
        }
        if self.config.token:
            headers["Authorization"] = f"Bearer {self.config.token}"
        request = urllib.request.Request(  # noqa: S310 - scheme checked in __init__
            self.endpoint, data=json.dumps(body).encode(), headers=headers, method="POST"
        )
        try:
            with urllib.request.urlopen(request, timeout=self.config.timeout_seconds) as response:  # noqa: S310
                return json.loads(response.read(MAX_RESPONSE_BYTES))
        except urllib.error.HTTPError as exc:
            raise PolicyUnavailable(f"OPA answered {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise PolicyUnavailable(f"OPA could not be reached ({type(exc).__name__})") from exc
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise PolicyUnavailable("OPA did not return JSON") from exc


def parse_decision(payload: Any) -> Decision:
    """Read OPA's `{"result": ...}`. The result may be a boolean or an object with `allow`."""
    if not isinstance(payload, dict) or "result" not in payload:
        raise PolicyUnavailable("OPA returned no result: is the policy loaded at the configured path?")
    result = payload["result"]
    if isinstance(result, bool):
        return Decision(allow=result)
    if not isinstance(result, dict) or not isinstance(result.get("allow"), bool):
        raise PolicyUnavailable("OPA's result must be a boolean or an object with a boolean `allow`")
    reason = result.get("reason")
    return Decision(
        allow=result["allow"],
        roles=_strings(result, "roles"),
        access_groups=_strings(result, "access_groups"),
        reason=reason[:MAX_REASON_CHARS] if isinstance(reason, str) and reason else None,
    )


def _strings(result: dict[str, Any], key: str) -> frozenset[str] | None:
    if key not in result or result[key] is None:
        return None
    value = result[key]
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise PolicyUnavailable(f"OPA's `{key}` must be a list of strings")
    return frozenset(value)
