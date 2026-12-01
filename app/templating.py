from __future__ import annotations

from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates
from markupsafe import Markup

from app import config
from app.models import HOLD_REASON_LABEL, VISIT_TYPES, Role, Status
from app.views import local

templates = Jinja2Templates(directory=str(Path(__file__).resolve().parent / "templates"))

STATUS_STYLE = {
    Status.AWAITING_NURSE_NOTES: "bg-slate-100 text-slate-700 ring-slate-300",
    Status.PROCESSING: "bg-indigo-50 text-indigo-700 ring-indigo-200",
    Status.ON_HOLD: "bg-amber-50 text-amber-800 ring-amber-300",
    Status.CODER_REVIEW: "bg-sky-50 text-sky-700 ring-sky-200",
    Status.QA_REVIEW: "bg-violet-50 text-violet-700 ring-violet-200",
    Status.WRITING_TO_EMR: "bg-indigo-50 text-indigo-700 ring-indigo-200",
    Status.EMR_WRITE_FAILED: "bg-rose-50 text-rose-700 ring-rose-300",
    Status.READY_TO_BILL: "bg-emerald-50 text-emerald-700 ring-emerald-300",
}


def status_badge(status: str) -> Markup:
    return Markup(
        f'<span class="inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium ring-1 ring-inset '
        f'{STATUS_STYLE.get(status, "")}">{Status.LABEL.get(status, status)}</span>'
    )


def qs(request: Request, **overrides) -> str:
    """Current query string with overrides (None removes a key). Changing filters resets to page 1."""
    from urllib.parse import urlencode

    params = dict(request.query_params)
    if any(k not in ("page",) for k in overrides):
        params.pop("page", None)
    for k, v in overrides.items():
        if v is None or v == "":
            params.pop(k, None)
        else:
            params[k] = str(v)
    return "?" + urlencode(params) if params else "?"


def dur(seconds: float, long: bool = False) -> str:
    """Hours (and days for long spans) from seconds, e.g. 36h, 45m, 6d 6h (150h)."""
    h = seconds / 3600
    if h < 1:
        return f"{seconds / 60:.0f}m"
    if long and h >= 24:
        d, rem = divmod(h, 24)
        return f"{d:.0f}d {rem:.0f}h ({h:.0f}h)"
    return f"{h:.1f}h" if h < 10 else f"{h:.0f}h"


def fmt_date(d) -> str:
    return d.strftime("%m/%d/%Y") if d else ""


templates.env.globals.update(
    Status=Status, Role=Role, status_badge=status_badge, local=local, fmt_date=fmt_date,
    HOLD_REASON_LABEL=HOLD_REASON_LABEL, config=config, qs=qs, dur=dur, VISIT_TYPES=VISIT_TYPES,
)


def render(request: Request, name: str, ctx: dict | None = None, status_code: int = 200):
    ctx = dict(ctx or {})
    ctx["flashes"] = request.session.pop("flash", []) if "session" in request.scope else []
    ctx["request"] = request
    return templates.TemplateResponse(request, name, ctx, status_code=status_code)
