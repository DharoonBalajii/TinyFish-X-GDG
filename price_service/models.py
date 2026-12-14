"""Pydantic models shared by the pipeline, the store, the MCP tools and the web page."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

Status = Literal["ok", "out_of_stock", "not_found", "blocked", "failed", "low_confidence", "pending"]
BenefitType = Literal["instant", "cashback", "emi_interest", "no_cost_emi", "exchange", "coupon", "other"]
Instrument = Literal["credit", "debit", "credit/debit", "emi", "upi", "any"]


class ProductSpec(BaseModel):
    brand: str
    model: str
    ram_gb: Optional[int] = None
    storage_gb: Optional[int] = None
    colour: Optional[str] = None
    raw_query: str = ""

    def key(self) -> str:
        return "|".join(str(x or "").lower() for x in (self.brand, self.model, self.ram_gb, self.storage_gb, self.colour))

    def label(self) -> str:
        parts = [self.brand, self.model]
        if self.ram_gb:
            parts.append(f"{self.ram_gb}GB RAM")
        if self.storage_gb:
            parts.append(f"{self.storage_gb // 1024}TB" if self.storage_gb >= 1024 and self.storage_gb % 1024 == 0
                         else f"{self.storage_gb}GB")
        if self.colour:
            parts.append(self.colour)
        return " ".join(parts)


class Card(BaseModel):
    bank: str
    type: Literal["credit", "debit"]


class Offer(BaseModel):
    provider: Optional[str] = None          # bank or wallet, e.g. "HDFC", "Amazon Pay ICICI"
    providers: list[str] = Field(default_factory=list)
    instrument: Instrument = "any"
    benefit_type: BenefitType = "other"
    amount: Optional[int] = None
    percent: Optional[float] = None
    cap: Optional[int] = None
    min_order_value: Optional[int] = None
    validity: Optional[str] = None
    terms_url: Optional[str] = None
    raw_text: str
    unclear: list[str] = Field(default_factory=list)   # conditions we could not read
    discount: Optional[int] = None          # computed for the listed price when eligible
    eligible: bool = False
    note: Optional[str] = None


class Evidence(BaseModel):
    tinyfish_run_id: Optional[str] = None
    streaming_url: Optional[str] = None
    sources: list[str] = Field(default_factory=list)    # "search", "fetch", "agent", "cache"
    raw_snippets: list[str] = Field(default_factory=list)


class RetailerResult(BaseModel):
    retailer: str
    retailer_label: str
    status: Status
    reason: Optional[str] = None
    listed_title: Optional[str] = None
    matched_variant: Optional[str] = None
    listed_price: Optional[int] = None
    mrp: Optional[int] = None
    discount_pct: Optional[float] = None
    price_range: Optional[list[int]] = None
    seller: Optional[str] = None
    is_retailer_own_seller: Optional[bool] = None
    availability: Optional[str] = None
    delivery_estimate: Optional[str] = None
    delivery_for_pincode: Optional[bool] = None
    offers: list[Offer] = Field(default_factory=list)
    offers_read: bool = False
    effective_price: Optional[int] = None
    effective_label: Optional[str] = None   # "if you have a HDFC credit card" when no cards declared
    basis: Optional[str] = None
    match_confidence: float = 0.0
    product_url: Optional[str] = None
    retrieved_at: str
    cached: bool = False
    evidence: Evidence = Field(default_factory=Evidence)


class Recommendation(BaseModel):
    lowest_effective: Optional[str] = None   # retailer key
    lowest_listed: Optional[str] = None
    tradeoffs: list[str] = Field(default_factory=list)
    over_budget: list[str] = Field(default_factory=list)
    verify_note: Optional[str] = None
    card_tips: list[str] = Field(default_factory=list)


class PriceCheckRun(BaseModel):
    run_id: str
    chat_id: str
    spec: ProductSpec
    pincode: Optional[str] = None
    cards: list[Card] = Field(default_factory=list)
    budget: Optional[int] = None
    results: list[RetailerResult] = Field(default_factory=list)
    recommendation: Recommendation = Field(default_factory=Recommendation)
    started_at: str
    finished_at: Optional[str] = None
    state: Literal["running", "done", "error"] = "running"
