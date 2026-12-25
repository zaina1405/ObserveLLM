"""Public REST API, payments webhook and admin endpoints."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.config import Settings
from app.payments.provider import CATALOG, PaymentError
from app.security import clean_display_name, get_app_settings, rate_limit, require_admin

router = APIRouter(prefix="/api")
admin = APIRouter(prefix="/api/admin", dependencies=[Depends(require_admin)])


def rt(request: Request):
    return request.app.state.runtime


# ------------------------------------------------------------------ public
@router.get("/health")
def health(request: Request):
    r = rt(request)
    return {"ok": True, "tick": r.sim.tick, "running": r._task is not None and not r._task.done()}


@router.get("/state", dependencies=[Depends(rate_limit("read"))])
def state(request: Request):
    return rt(request).sim.public_state()


@router.get("/world", dependencies=[Depends(rate_limit("read"))])
def world(request: Request):
    msg = rt(request).hello_message()
    return {"world": msg["world"], "objects": msg["objects"]}


@router.get("/feed", dependencies=[Depends(rate_limit("read"))])
def feed(request: Request, limit: int = 50):
    sim = rt(request).sim
    limit = max(1, min(200, limit))
    return [e.to_dict(sim) for e in list(sim.feed)[-limit:]]


@router.get("/history", dependencies=[Depends(rate_limit("read"))])
def history(request: Request):
    r = rt(request)
    return {
        "graves": r.sim.state.graves[-50:],
        "discoveries": r.sim.state.world_discoveries,
        "generation": r.sim.state.generation,
        "milestones": r.db.history(("discovery", "build", "death", "birth", "eye", "mystery", "aim", "write", "name"), 100),
        # the creatures' own books, newest first; their words, already cleaned
        "books": [{"title": b["title"], "author": b["author"], "generation": b["generation"], "pages": b["pages"],
                   "in_library": b["shelved"]} for b in reversed(list(r.sim.state.written.values())) if b["pages"]][:30],
    }


@router.get("/diary", dependencies=[Depends(rate_limit("read"))])
def diary(request: Request, limit: int = 30):
    """The creatures' nightly pages, newest first."""
    return rt(request).db.diaries(max(1, min(100, limit)))


@router.get("/creatures/{creature_id}/mind", dependencies=[Depends(rate_limit("read"))])
def mind(request: Request, creature_id: int, limit: int = 40):
    """Nothing is hidden from viewers: anyone can read the creature's memories."""
    sim = rt(request).sim
    if creature_id not in sim.memories:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such creature")
    mem = sim.memories[creature_id]
    limit = max(1, min(100, limit))
    return {
        "beliefs": list(mem.core),
        "reflections": [m.to_dict() for m in mem.reflections(10)],
        "recent": [m.to_dict() for m in mem.recent(limit)],
    }


@router.get("/creatures/{creature_id}/brain", dependencies=[Depends(rate_limit("read"))])
def brain(request: Request, creature_id: int, limit: int = 10):
    """Step-by-step record of how the creature reached its latest decisions:
    senses -> recalled memories -> thought -> proposed plan -> accepted plan."""
    r = rt(request)
    if creature_id not in r.sim.creatures:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such creature")
    traces = list(r.traces.get(creature_id, []))[-max(1, min(25, limit)):]
    mem = r.sim.memories[creature_id]
    return {
        "traces": traces[::-1],
        "memory_map": [
            {"tick": m.tick, "kind": m.kind, "importance": m.importance, "text": m.text}
            for m in mem.memories[-120:]
        ],
    }




# ------------------------------------------------------------------- gifts
@router.get("/gifts", dependencies=[Depends(rate_limit("read"))])
def gifts(request: Request, settings: Settings = Depends(get_app_settings)):
    r = rt(request)
    return {
        "enabled": settings.payment_provider != "disabled",
        "test_mode": settings.payment_provider == "dev",
        "catalog": [
            {"id": g.id, "name": g.name, "blurb": g.blurb, "amount_cents": g.amount_cents, "available": g.available}
            for g in CATALOG.values()
        ],
        "recent": r.db.recent_gifts(10),
    }


class CheckoutIn(BaseModel):
    gift_id: str = Field(max_length=32)
    display_name: str | None = Field(default=None, max_length=40)


@router.post("/gifts/checkout", dependencies=[Depends(rate_limit("checkout", 6, 3))])
async def checkout(body: CheckoutIn, request: Request, settings: Settings = Depends(get_app_settings)):
    r = rt(request)
    gift = CATALOG.get(body.gift_id)
    if not gift or not gift.available:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown gift")
    order_id = r.new_order_id()
    r.db.create_order(order_id, gift.id, clean_display_name(body.display_name), gift.amount_cents, "usd")
    try:
        result = await request.app.state.payments.create_checkout(order_id, gift, settings.public_base_url)
    except PaymentError as e:
        r.db.set_order_status(order_id, "failed")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e)) from None
    if result.completed:  # dev provider only
        r.db.set_order_status(order_id, "paid", "dev", only_from="pending")
        r.fulfil(order_id)
    return {"order_id": order_id, "checkout_url": result.checkout_url, "completed": result.completed}


@router.post("/payments/webhook", dependencies=[Depends(rate_limit("webhook", 120))])
async def payments_webhook(request: Request):
    r = rt(request)
    body = await request.body()
    try:
        event = request.app.state.payments.verify_webhook({k.lower(): v for k, v in request.headers.items()}, body)
    except PaymentError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid webhook") from None
    if not r.db.mark_webhook_seen(event.id):
        return {"ok": True, "duplicate": True}
    if event.type == "payment.succeeded":
        if r.db.set_order_status(event.order_id, "paid", event.provider_ref, only_from="pending"):
            r.fulfil(event.order_id)
    elif event.type == "payment.failed":
        r.db.set_order_status(event.order_id, "failed", event.provider_ref, only_from="pending")
    return {"ok": True}


# ------------------------------------------------------------------- admin
@admin.get("/stats")
def stats(request: Request):
    r = rt(request)
    return {
        "tick": r.sim.tick,
        "paused": r.sim.paused,
        "viewers": r.ws.unique_viewers,
        "sockets": len(r.ws.sockets),
        "budget": r.budget.summary(),
        "spend_history": r.db.spend_history(),
        "creatures": [
            {"id": c.id, "name": c.name, "spent_usd": round(c.spent_usd, 4), "budget_usd": c.budget_usd, "brain": c.brain_mode}
            for c in r.sim.alive()
        ],
        "brain_provider": r.s.brain_provider,
        "model": r.s.brain_model,
    }


@admin.get("/thoughts")
def admin_thoughts(request: Request, limit: int = 200, creature_id: int | None = None):
    """Full decision log (including token counts) for debugging and tuning."""
    return rt(request).db.thoughts(max(1, min(2000, limit)), creature_id)


@admin.post("/pause")
def pause(request: Request):
    rt(request).sim.paused = True
    return {"paused": True}


@admin.post("/resume")
def resume(request: Request):
    rt(request).sim.paused = False
    return {"paused": False}


class AdminGiftIn(BaseModel):
    gift_id: str = Field(max_length=32)


@admin.post("/gift")
def admin_gift(body: AdminGiftIn, request: Request):
    r = rt(request)
    gift = CATALOG.get(body.gift_id)
    if not gift or not gift.items:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown gift")
    order_id = r.new_order_id()
    r.db.create_order(order_id, gift.id, "the keeper", 0, "usd")
    r.db.set_order_status(order_id, "paid", "admin", only_from="pending")
    return {"delivered": r.fulfil(order_id), "order_id": order_id}


class FriendIn(BaseModel):
    budget_usd: float = Field(gt=0, le=50)


@admin.post("/friend")
def admin_friend(body: FriendIn, request: Request):
    """Spawn a friend creature with its own prepaid LLM budget. When the
    budget is used up it fades away."""
    c = rt(request).sim.spawn_friend(body.budget_usd)
    return {"id": c.id, "name": c.name, "budget_usd": c.budget_usd}


class ResetIn(BaseModel):
    confirm: Literal["RESET THE WORLD"]


@admin.post("/reset")
async def reset(body: ResetIn, request: Request):
    r = rt(request)
    r.save()
    r.db.archive_snapshot("admin reset")
    r.new_world()
    await r.ws.broadcast(r.hello_message())
    return {"ok": True, "tick": r.sim.tick}
