from __future__ import annotations

import asyncio

from coach.agents import (
    RunLog,
    ShopperRegistry,
    build_orchestrator,
    compact_history,
    extract_gift_ideas,
    gift_request,
    product_url_allowed,
    public_domain,
    recipient_prompt,
    recipient_tool_name,
    retailer_results,
)
from coach.knowledge import LocalKnowledgeStore, default_state
from coach.schemas import GiftSuggestion, Recipient
from coach.search import SearchResult
from tests.conftest import (
    FakeGiftExtractor,
    FakeSearch,
    ScriptedChatModel,
    save_recipient,
)

ETSY_HIT = SearchResult(
    "Handmade speckled mug",
    "https://www.etsy.com/listing/123456/handmade-speckled-mug",
    "A small-batch stoneware mug for tea and slow mornings.",
)


def test_product_urls_must_be_https_on_the_retailers_domain():
    etsy = next(i for i in default_state().integrations if i.id == "etsy")
    assert product_url_allowed(ETSY_HIT.url, etsy)
    assert not product_url_allowed("http://www.etsy.com/listing/123456/mug", etsy)
    assert not product_url_allowed("https://evil.example/listing/123456/mug", etsy)
    assert not product_url_allowed("https://www.etsy.com/search?q=mug", etsy)
    assert not product_url_allowed("https://www.etsy.com.evil.example/listing/123456/mug", etsy)


def test_custom_domains_reject_local_and_non_dns_values():
    assert public_domain("UncommonGoods.com") == "uncommongoods.com"
    assert public_domain("https://uncommongoods.com") is None
    assert public_domain("localhost") is None
    assert public_domain("127.0.0.1") is None
    assert public_domain("shop.internal") is None


def test_retailer_results_are_filtered_and_source_numbered():
    integration = next(i for i in default_state().integrations if i.id == "etsy")
    search = FakeSearch({"pottery": [
        ETSY_HIT,
        SearchResult("Search page", "https://www.etsy.com/search?q=pottery", "not a product"),
        SearchResult("Other host", "https://example.com/listing/1", "not Etsy"),
    ]})
    results = retailer_results(search, integration, "pottery")
    assert [r.url for r in results] == [ETSY_HIT.url]
    log = RunLog()
    rows = log.add_products("r-maya", "Etsy", results)
    assert rows[0]["source"] == 0 and log.for_recipient("r-maya")[0].url == ETSY_HIT.url
    assert log.add_products("r-maya", "Etsy", results) == []  # de-duplicated


def test_recipient_prompt_contains_only_that_person():
    maya = Recipient(id="r-maya", name="Maya", likes=["pottery"], hints="New apartment")
    prompt = recipient_prompt(maya)
    assert "Maya" in prompt and "pottery" in prompt and "New apartment" in prompt
    assert "Alex" not in prompt


def registry_for(store, models, search=None, checker=None):
    """A registry whose model factory hands out the scripted models in order."""
    queue = list(models)
    return ShopperRegistry(store=store, model_factory=lambda purpose: queue.pop(0),
                           web=search or FakeSearch(), checker=checker)


def ask(shopper, prompt, store):
    return asyncio.run(shopper.ask(prompt, store.load("local-user").integrations))


def test_recipient_agent_calls_search_and_observes_only_real_links(store):
    recipient = save_recipient(store)
    model = ScriptedChatModel([
        {"tool": "search_retailer", "input": {"retailer": "etsy", "query": "pottery tea"}},
        {"text": "A handmade mug fits Maya's pottery interest."},
    ])
    shopper = registry_for(store, [model], FakeSearch({"pottery": [ETSY_HIT]})).get("local-user", recipient)

    text, log = ask(shopper, gift_request(recipient), store)
    assert "handmade mug" in text
    assert [p.url for p in log.products] == [ETSY_HIT.url]
    assert model.calls[1]["tools"] == [
        "search_retailer", "update_my_notes", "list_retailers", "register_retailer"
    ]


def test_each_person_gets_one_agent_that_is_reused_with_its_history(store):
    recipient = save_recipient(store)
    model = ScriptedChatModel([{"text": "First ideas."}, {"text": "Cheaper ideas."}])
    registry = registry_for(store, [model])  # only one model: a second build would fail

    first = registry.get("local-user", recipient)
    ask(first, gift_request(recipient), store)
    second = registry.get("local-user", recipient)
    ask(second, gift_request(recipient, "Keep it under $30."), store)

    assert second is first and second.agent is first.agent
    seen = str(model.calls[-1]["messages"])
    assert "First ideas." in seen and "Keep it under $30." in seen


def test_the_agent_can_rewrite_its_own_system_prompt(store):
    recipient = save_recipient(store)
    model = ScriptedChatModel([
        {"tool": "update_my_notes", "input": {"notes": "Budget is $30. Already owns a teapot."}},
        {"text": "Noted."},
        {"text": "Here are ideas under $30."},
    ])
    shopper = registry_for(store, [model]).get("local-user", recipient)

    ask(shopper, "Her budget is $30 and she has a teapot.", store)
    assert "Budget is $30" in shopper.agent.system_prompt
    ask(shopper, gift_request(recipient), store)
    assert "Already owns a teapot" in model.calls[-1]["system_prompt"]
    assert store.load_shopper("local-user", recipient.id).notes.startswith("Budget is $30")


def test_a_restart_rebuilds_the_agent_from_saved_notes_and_history(store, settings):
    recipient = save_recipient(store)
    model = ScriptedChatModel([
        {"tool": "update_my_notes", "input": {"notes": "Prefers blue glazes."}},
        {"text": "Saved that."},
    ])
    ask(registry_for(store, [model]).get("local-user", recipient), "She loves blue glazes.", store)

    reborn_model = ScriptedChatModel([{"text": "Blue mugs it is."}])
    fresh_store = LocalKnowledgeStore(settings.data_dir)  # new process, same data
    reborn = registry_for(fresh_store, [reborn_model]).get("local-user", recipient)
    ask(reborn, gift_request(recipient), fresh_store)

    call = reborn_model.calls[0]
    assert "Prefers blue glazes." in call["system_prompt"]
    assert "She loves blue glazes." in str(call["messages"])


def test_editing_a_person_keeps_their_agent_and_refreshes_its_facts(store):
    recipient = save_recipient(store)
    registry = registry_for(store, [ScriptedChatModel()])
    shopper = registry.get("local-user", recipient)
    edited = recipient.model_copy(update={"likes": ["ceramics", "jazz"]})
    assert registry.get("local-user", edited) is shopper
    assert "jazz" in shopper.agent.system_prompt


def test_forgetting_a_person_deletes_their_saved_agent(store):
    recipient = save_recipient(store)
    registry = registry_for(store, [ScriptedChatModel([{"text": "ok"}])])
    ask(registry.get("local-user", recipient), gift_request(recipient), store)
    assert store.load_shopper("local-user", recipient.id) is not None
    registry.forget("local-user", recipient.id)
    assert store.load_shopper("local-user", recipient.id) is None
    assert registry.peek("local-user", recipient.id) is None


def test_saved_history_is_text_only_and_alternates():
    messages = [
        {"role": "user", "content": [{"text": "Find gifts"}]},
        {"role": "assistant", "content": [{"text": "Searching."}, {"toolUse": {"toolUseId": "t", "name": "x", "input": {}}}]},
        {"role": "user", "content": [{"toolResult": {"toolUseId": "t", "content": [{"text": "raw"}]}}]},
        {"role": "assistant", "content": [{"text": "Try a mug."}]},
    ]
    compact = compact_history(messages)
    assert [m["role"] for m in compact] == ["user", "assistant"]
    assert compact[1]["content"][0]["text"] == "Searching.\nTry a mug."
    assert "toolUse" not in str(compact) and "raw" not in str(compact)


def test_orchestrator_gets_one_reused_shopper_tool_per_person(store):
    save_recipient(store)
    state = store.load("local-user")
    state.recipients.append(Recipient(id="r-alex", name="Alex", likes=["climbing"]))
    registry = registry_for(store, [ScriptedChatModel(), ScriptedChatModel(), ScriptedChatModel(), ScriptedChatModel()])

    def build():
        return build_orchestrator(state=state, user_id="local-user", registry=registry,
                                  model_factory=lambda purpose: ScriptedChatModel(), log=RunLog())

    orchestrator = build()
    names = set(orchestrator.tool_names)
    assert {"shop_for_r_maya", "shop_for_r_alex"} <= names
    maya = registry.peek("local-user", "r-maya")
    build()
    assert registry.peek("local-user", "r-maya") is maya  # a second chat turn reuses the agent
    assert recipient_tool_name("r-maya") == "shop_for_r_maya"


class FakeChecker:
    def __init__(self, dead):
        self.dead = set(dead)

    def filter_live(self, urls, allowed):
        return {u: "dead" if u in self.dead else "live" for u in urls}


def test_dead_product_links_are_dropped_before_the_agent_sees_them():
    integration = next(i for i in default_state().integrations if i.id == "amazon")
    gone = SearchResult("Old item", "https://www.amazon.com/dp/B0FG14C6RC", "removed")
    live = SearchResult("Live item", "https://www.amazon.com/dp/B07CPJF2BG", "for sale")
    search = FakeSearch({"coffee": [gone, live]})
    results = retailer_results(search, integration, "coffee", checker=FakeChecker([gone.url]))
    assert [r.url for r in results] == [live.url]


def test_extraction_uses_only_observed_urls_and_15_words(store):
    recipient = save_recipient(store)
    log = RunLog()
    log.add_products(recipient.id, "Etsy", [ETSY_HIT])
    extractor = FakeGiftExtractor()

    ideas = asyncio.run(extract_gift_ideas(
        extraction_model=extractor,
        recipient=recipient,
        agent_text="The handmade mug is a good fit.",
        hits=log.for_recipient(recipient.id),
    ))
    assert len(ideas) == 1
    idea = ideas[0]
    assert idea.url == ETSY_HIT.url and idea.retailer == "Etsy"
    assert len(idea.description.split()) == 15
    assert "OBSERVED PRODUCT LINKS" in extractor.prompts[0]


def test_bad_source_index_falls_back_to_real_search_results(store):
    recipient = save_recipient(store)
    log = RunLog()
    log.add_products(recipient.id, "Etsy", [ETSY_HIT])
    extractor = FakeGiftExtractor(GiftSuggestion(source_index=99, title="Fake", description="Fake"))
    ideas = asyncio.run(extract_gift_ideas(
        extraction_model=extractor, recipient=recipient, agent_text="", hits=log.for_recipient(recipient.id),
    ))
    assert [i.url for i in ideas] == [ETSY_HIT.url]
    assert len(ideas[0].description.split()) <= 15