"""Orchestrator test with a mocked TinyFish client: one retailer failing must not stop the others."""

import asyncio

import pytest

from price_service.models import Card, ProductSpec
from price_service.pipeline import Pipeline
from price_service.store import Store
from price_service.tinyfish import AgentOutcome, TinyFishError

SPEC = ProductSpec(brand="Acme", model="Phone 9", storage_gb=128, colour="black")
PAGES = {
    "https://www.amazon.in/dp/B000000001": "# Acme Phone 9 128 GB Black\n\n₹40,000.00\n\nM.R.P.: ₹50,000.00\n\nIn stock",
    "https://www.flipkart.com/acme-phone-9/p/itm0000000000001": "# Acme Phone 9 (Black, 128 GB)\n\n₹41,000\n\nSeller: Some Shop\n",
    "https://www.reliancedigital.in/product/acme-phone-9-128-gb-black-1234": "# Acme Phone 9 128 GB, Black\n\n₹42,000.00\n\nMRP ₹50,000.00",
}
SEARCH = {
    "amazon.in": "https://www.amazon.in/Acme-Phone-9/dp/B000000001",
    "flipkart.com": "https://flipkart.com/acme-phone-9/p/itm0000000000001",
    "croma.com": "https://www.croma.com/acme-phone-9/p/123456",
    "reliancedigital.in": "https://reliancedigital.in/product/acme-phone-9-128-gb-black-1234",
}


class FakeTF:
    def __init__(self, fail_search_for=None):
        self.fail = fail_search_for

    async def search(self, query, *, include_domains=None, **_):
        if include_domains == self.fail:
            raise TinyFishError("search: HTTP 500", transient=True)
        return [{"url": SEARCH[include_domains], "title": "Acme Phone 9 128GB Black"}]

    async def fetch(self, urls, **_):
        res, errs = [], []
        for u in urls:
            if u in PAGES:
                res.append({"url": u, "title": "Acme Phone 9", "text": PAGES[u]})
            else:
                errs.append({"url": u, "error": "empty_content"})
        return {"results": res, "errors": errs}

    async def agent(self, url, goal, **_):
        await asyncio.sleep(0)
        if "amazon" in url:
            return AgentOutcome(status="COMPLETED", run_id="r1", result={
                "status": "ok", "title": "Acme Phone 9 128 GB Black", "selling_price_text": "₹40,000.00",
                "offers": [{"title": "Bank Offer", "conditions_text": "Flat ₹2,000 Instant Discount on HDFC Bank Credit Cards"}]})
        if "flipkart" in url:
            return AgentOutcome(status="COMPLETED", run_id="r2", result={"status": "blocked", "offers": []})
        return AgentOutcome(status="TIMEOUT", run_id="r3")

    async def cancel_run(self, run_id):
        pass


@pytest.mark.asyncio
async def test_one_failed_retailer_does_not_stop_the_others(tmp_path):
    pipe = Pipeline(FakeTF(fail_search_for="croma.com"), Store(tmp_path / "t.db"), agent_slots=4, agent_deadline=30)
    run = await pipe.run("test:1", SPEC, None, [Card(bank="HDFC", type="credit")])
    by = {r.retailer: r for r in run.results}
    assert [r.retailer for r in run.results] == ["amazon", "flipkart", "croma", "reliance"]
    assert by["croma"].status == "failed" and "TinySearch failed" in by["croma"].reason
    assert by["amazon"].status == "ok" and by["amazon"].effective_price == 38000 and by["amazon"].offers_read
    # Flipkart's agent hit a CAPTCHA, but Fetch had the price: shown, with offers marked not read.
    assert by["flipkart"].status == "ok" and by["flipkart"].listed_price == 41000 and not by["flipkart"].offers_read
    assert "bot check" in by["flipkart"].reason
    assert by["reliance"].status == "ok" and by["reliance"].listed_price == 42000
    assert run.recommendation.lowest_effective == "amazon"
    assert run.state == "done"
    assert all(r.status and (r.status == "ok" or r.reason) for r in run.results)
