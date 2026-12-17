"""Strands agents for the Holiday Helper.

One orchestrator talks to the user. Each recipient gets a separate specialist agent with only
that person's facts in its prompt. The orchestrator receives those specialists as tools, so it
can shop for one person or several without sharing one person's preferences with another.

Retailer access is a registry of declarative search adapters. An agent may register a new public
retailer domain, but it cannot write or execute code: the only operation is public web search,
followed by strict domain and product-path checks. Product cards can only use URLs that this
code observed in search results, never URLs invented by the model.
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import re
import threading
import uuid
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from strands import Agent, tool
from strands.agent.conversation_manager import SlidingWindowConversationManager

from .links import LinkChecker
from .schemas import (
    GiftExtraction,
    GiftIdea,
    Integration,
    KnowledgeState,
    Recipient,
    ShopperMemory,
)
from .search import SearchResult, SearchUnavailable, WebSearch


def now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def recipient_tool_name(recipient_id: str) -> str:
    return f"shop_for_{recipient_id.replace('-', '_')}"


@dataclass(frozen=True)
class ProductHit:
    source_index: int
    recipient_id: str
    retailer: str
    title: str
    url: str
    snippet: str


@dataclass
class RunLog:
    """What the code saw, which is the only source of product links."""

    products: list[ProductHit] = field(default_factory=list)
    tool_names: list[str] = field(default_factory=list)
    integrations_added: list[str] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add_tool(self, name: str) -> None:
        with self._lock:
            if name not in self.tool_names:
                self.tool_names.append(name)

    def add_products(self, recipient_id: str, retailer: str, results: list[SearchResult]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        with self._lock:
            known = {p.url for p in self.products}
            for result in results:
                if result.url in known:
                    continue
                hit = ProductHit(
                    source_index=len(self.products),
                    recipient_id=recipient_id,
                    retailer=retailer,
                    title=result.title,
                    url=result.url,
                    snippet=result.snippet,
                )
                self.products.append(hit)
                known.add(hit.url)
                rows.append({"source": hit.source_index, "title": hit.title, "url": hit.url,
                             "snippet": hit.snippet})
        return rows

    def for_recipient(self, recipient_id: str) -> list[ProductHit]:
        with self._lock:
            return [p for p in self.products if p.recipient_id == recipient_id]


def integration_for(integrations: list[Integration], retailer_id: str) -> Integration | None:
    wanted = retailer_id.strip().casefold()
    return next((i for i in integrations if i.id == wanted or i.name.casefold() == wanted), None)


def host_matches(host: str, domain: str) -> bool:
    """Only the named public host or its www alias, never an arbitrary subdomain."""
    host, domain = host.casefold().rstrip("."), domain.casefold().rstrip(".")
    return host in {domain, f"www.{domain}"}


def product_url_allowed(url: str, integration: Integration) -> bool:
    """HTTPS, an allowed retailer host, and a product-looking path."""
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    if parsed.scheme != "https" or not parsed.hostname:
        return False
    if not any(host_matches(parsed.hostname, d) for d in integration.domains):
        return False
    path = parsed.path or "/"
    if integration.product_path_hints:
        return any(hint.casefold() in path.casefold() for hint in integration.product_path_hints)
    blocked = ("/search", "/gp/browse", "/c/", "/cart", "/account")
    return path not in {"/", "/s", "/b"} and not path.casefold().startswith(blocked)


def public_domain(value: str) -> str | None:
    """A DNS name only: no scheme, credentials, port, path or local/IP address."""
    domain = value.strip().casefold().rstrip(".").removeprefix("www.")
    if not domain or len(domain) > 253 or any(c in domain for c in "/:@[]"):
        return None
    if domain == "localhost" or domain.endswith((".local", ".internal", ".localhost")):
        return None
    try:
        ipaddress.ip_address(domain)
        return None
    except ValueError:
        pass
    labels = domain.split(".")
    if len(labels) < 2 or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", x) for x in labels):
        return None
    return domain


def retailer_results(
    web: WebSearch,
    integration: Integration,
    query: str,
    max_results: int = 6,
    checker: LinkChecker | None = None,
) -> list[SearchResult]:
    """Try a product-path search first, then a broader same-domain search.

    Search engines do not all understand path-scoped queries. The fallback only changes the
    query text; the domain and product-path checks stay exactly the same. With a checker, links
    that now answer 404 (a removed product still in the search index) are dropped.
    """
    queries = [f"{integration.query_prefix} {query}".strip()]
    if integration.domains:
        broad = f"site:{integration.domains[0]} {query}".strip()
        if broad not in queries:
            queries.append(broad)
    for search_query in queries:
        results = web.search(search_query, max_results=max_results * 2)
        products = [r for r in results if product_url_allowed(r.url, integration)]
        if checker and products:
            verdicts = checker.filter_live(
                [r.url for r in products], lambda u: product_url_allowed(u, integration)
            )
            products = [r for r in products if verdicts.get(r.url) != "dead"]
        if products:
            return products[:max_results]
    return []


@dataclass
class RunContext:
    """Per-request inputs for tools that live longer than one request.

    A shopper agent is built once and reused, so its tools cannot capture one request's
    retailer list or run log. They read them from this object, which each request refreshes.
    """

    integrations: list[Integration]
    log: RunLog
    searches: int = 0


def make_registry_tools(ctx: RunContext) -> list[Any]:
    """Tools shared by the orchestrator and specialists: list and safely add search adapters."""

    @tool
    def list_retailers() -> str:
        """List the retailer search adapters available to the shopping agents."""
        ctx.log.add_tool("list_retailers")
        return json.dumps([
            {"id": i.id, "name": i.name, "domains": i.domains, "skill": i.skill}
            for i in ctx.integrations
        ])

    @tool
    def register_retailer(name: str, domain: str, product_path_hint: str = "") -> str:
        """Add a public retailer as a declarative search adapter.

        Use this only when the user names a store that is not already available. The domain must
        be a public DNS name such as uncommongoods.com, with no scheme or path. This does not
        create code; it lets search_retailer run site-restricted public web searches.

        Args:
            name: Display name for the retailer.
            domain: Public DNS name, without https:// or a path.
            product_path_hint: Optional URL path fragment that marks a product page, such as /products/.
        """
        ctx.log.add_tool("register_retailer")
        integrations = ctx.integrations
        if len(integrations) >= 20:
            return json.dumps({"ok": False, "error": "The retailer registry is full."})
        host = public_domain(domain)
        clean_name = " ".join(name.split())[:60]
        if not host or not clean_name:
            return json.dumps({"ok": False, "error": "Enter a store name and a public domain like example.com."})
        existing = next(
            (i for i in integrations if any(host_matches(host, d) for d in i.domains)), None
        )
        if existing:
            return json.dumps({"ok": True, "retailer": existing.id, "already_available": True})
        base = re.sub(r"[^a-z0-9]+", "-", clean_name.casefold()).strip("-")[:24] or "store"
        integration_id = f"custom-{base}"[:31]
        suffix = 2
        while any(i.id == integration_id for i in integrations):
            integration_id = f"{integration_id[:27]}-{suffix}"[:31]
            suffix += 1
        hints = []
        hint = "/" + product_path_hint.strip().strip("/")[:60]
        if product_path_hint.strip() and re.fullmatch(r"/[A-Za-z0-9_./-]+", hint):
            hints = [hint]
        integration = Integration(
            id=integration_id,
            name=clean_name,
            domains=[host],
            query_prefix=f"site:{host}",
            product_path_hints=hints,
            skill=(
                f"Use this adapter when {clean_name} fits the recipient's stores. "
                "Only recommend HTTPS product pages found by public search."
            ),
            built_in=False,
        )
        integrations.append(integration)
        ctx.log.integrations_added.append(integration.id)
        return json.dumps({"ok": True, "retailer": integration.id, "domains": integration.domains})

    return [list_retailers, register_retailer]


MAX_SEARCHES_PER_RUN = 4
MAX_NOTES_CHARS = 1500
HISTORY_MESSAGES = 20  # kept in memory by Strands, and saved as compact text for restarts
HISTORY_TEXT_CHARS = 4000


def make_recipient_tools(
    recipient: Recipient,
    ctx: RunContext,
    web: WebSearch,
    checker: LinkChecker | None,
    on_notes: Callable[[str], str],
) -> list[Any]:

    @tool
    def search_retailer(retailer: str, query: str) -> str:
        """Search one retailer for real products and return product-page links.

        Args:
            retailer: Retailer id or name from list_retailers, such as amazon or etsy.
            query: A short product search based on this person's likes, brands and hints.
        """
        ctx.log.add_tool("search_retailer")
        integration = integration_for(ctx.integrations, retailer)
        if integration is None:
            return json.dumps({"ok": False, "error": f"Unknown retailer {retailer!r}. Call list_retailers."})
        if ctx.searches >= MAX_SEARCHES_PER_RUN:
            return json.dumps({"ok": False, "error": "Search limit reached for this request. Use the results you have."})
        ctx.searches += 1
        terms = " ".join(query.split())[:180]
        try:
            results = retailer_results(web, integration, terms, checker=checker)
        except SearchUnavailable as exc:
            return json.dumps({"ok": False, "error": str(exc)})
        rows = ctx.log.add_products(recipient.id, integration.name, results)
        return json.dumps({"ok": True, "retailer": integration.name, "results": rows})

    @tool
    def update_my_notes(notes: str) -> str:
        """Replace your saved notes about this person. They become part of your instructions.

        Use this when the user tells you something lasting about the person that is not in
        their profile: a budget, sizes, something they already own, a strong dislike, or a
        store to avoid. Write the complete notes each time; this replaces the old notes.
        Keep them short and factual. Never store anything about other people.

        Args:
            notes: The full, updated notes, at most 1500 characters.
        """
        ctx.log.add_tool("update_my_notes")
        saved = on_notes(notes)
        return json.dumps({"ok": True, "notes": saved})

    return [search_retailer, update_my_notes, *make_registry_tools(ctx)]


def recipient_prompt(recipient: Recipient, notes: str = "") -> str:
    def listing(values: list[str]) -> str:
        return ", ".join(values) if values else "none given"

    learned = notes.strip() or "none yet"
    return f"""You are the personal gift shopper for {recipient.name}.

Only use these facts about this one real person:
- Likes: {listing(recipient.likes)}
- Favorite brands: {listing(recipient.brands)}
- Stores they like: {listing(recipient.stores)}
- Hints: {recipient.hints or "none given"}

NOTES YOU SAVED EARLIER (from the user, kept across requests)
{learned}

You keep a running conversation. Later requests can add context, such as a budget or an idea the
user disliked. Use that context. When it is something that should apply to every future request,
save it with update_my_notes so it becomes part of these instructions.

Find up to four specific gifts that fit those facts. Call search_retailer before recommending
anything. Search with short, concrete product terms based on their interests and brands. Use a
store they named when it is available; otherwise choose a suitable retailer from list_retailers.
If they named an unavailable store, register_retailer can add its public website first.

Never invent a product, retailer, price or URL. Use only links returned by search_retailer.
Each recommendation needs a product title and a reason of 15 words or fewer. Do not recommend
gift cards, subscriptions, alcohol, weapons or age-restricted products unless the hints ask for them.
Do not discuss any other recipient."""


ORCHESTRATOR_PROMPT = """You are the AWS Holiday Helper orchestrator, a warm and concise gift-shopping assistant.

You talk to the user on the landing page. The people below are real individuals the user knows.
Each one has their own long-lived shopping agent, available as a tool named shop_for_<id>. That
agent remembers earlier requests about its person, so pass along any new context the user gives.

Routing rules:
- For a question about one person, call that person's specialist tool.
- For several people or everyone, call each relevant specialist tool, then compare the answers.
- Pass the user's new details (budget, dislikes, sizes) to the specialist in your request.
- Answer greetings, setup help and general gift questions yourself.
- Never invent a product or link. Product recommendations must come from a specialist's tool results.
- If the user asks for an unlisted store, use register_retailer once, then retry the specialist.
- Keep replies short and friendly. Mention which person each suggestion is for.

PEOPLE AND THEIR SPECIALIST TOOLS
{roster}"""


def compact_history(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A text-only copy of the conversation that is safe to save and to reload later.

    Tool calls and their results come in pairs that must stay together, and reasoning blocks are
    model-specific, so both are dropped. What remains is merged so roles still alternate, starts
    with a user turn, and is clipped to a small size.
    """
    compact: list[dict[str, Any]] = []
    for message in messages:
        role = message.get("role")
        texts = [b["text"] for b in message.get("content", []) if isinstance(b, dict) and b.get("text")]
        if role not in ("user", "assistant") or not texts:
            continue
        text = "\n".join(texts)[:HISTORY_TEXT_CHARS]
        if compact and compact[-1]["role"] == role:
            merged = compact[-1]["content"][0]["text"] + "\n" + text
            compact[-1]["content"][0]["text"] = merged[-HISTORY_TEXT_CHARS:]
        else:
            compact.append({"role": role, "content": [{"text": text}]})
    compact = compact[-HISTORY_MESSAGES:]
    while compact and compact[0]["role"] != "user":
        compact.pop(0)
    return compact


class Shopper:
    """One person's shopping agent, built once and reused for every request about them.

    The Strands Agent keeps its own conversation between requests. Its system prompt is the
    person's profile plus notes the agent saves for itself with update_my_notes. After each run
    the notes and a compact history are saved, so a restart rebuilds the same agent.
    """

    def __init__(
        self,
        *,
        user_id: str,
        recipient: Recipient,
        memory: ShopperMemory | None,
        model: Any,
        web: WebSearch,
        checker: LinkChecker | None,
        save: Callable[[ShopperMemory], None],
    ) -> None:
        self.user_id = user_id
        self.recipient = recipient
        self.notes = memory.notes if memory else ""
        self.ctx = RunContext(integrations=[], log=RunLog())
        self._save = save
        self.lock = asyncio.Lock()
        self.agent = Agent(
            model=model,
            name=f"gift-shopper-{recipient.id}",
            system_prompt=recipient_prompt(recipient, self.notes),
            tools=make_recipient_tools(recipient, self.ctx, web, checker, self._set_notes),
            messages=list(memory.messages) if memory else [],
            conversation_manager=SlidingWindowConversationManager(window_size=HISTORY_MESSAGES),
            callback_handler=None,
        )

    def _set_notes(self, notes: str) -> str:
        self.notes = " ".join(notes.split())[:MAX_NOTES_CHARS]
        self.agent.system_prompt = recipient_prompt(self.recipient, self.notes)
        return self.notes

    def update_profile(self, recipient: Recipient) -> None:
        """The user edited this person. Keep the history and notes; refresh the facts."""
        if recipient.model_dump(exclude={"updated_at"}) == self.recipient.model_dump(exclude={"updated_at"}):
            return
        self.recipient = recipient
        self.agent.system_prompt = recipient_prompt(recipient, self.notes)

    def memory(self) -> ShopperMemory:
        return ShopperMemory(
            recipient_id=self.recipient.id,
            notes=self.notes,
            messages=compact_history(self.agent.messages),
            updated_at=now_iso(),
        )

    async def ask(self, prompt: str, integrations: list[Integration]) -> tuple[str, RunLog]:
        """Send one more message to this person's agent. Requests about one person run in turn."""
        async with self.lock:
            self.ctx.integrations = integrations
            self.ctx.log = log = RunLog()
            self.ctx.searches = 0
            final = ""
            async for event in self.agent.stream_async(prompt):
                if "result" in event:
                    final = str(event["result"]).strip()
            await asyncio.to_thread(self._save, self.memory())
            return final, log


class ShopperRegistry:
    """Keeps every person's Shopper alive in this server process.

    The first request about a person builds their agent (from saved memory if there is any).
    Later requests reuse it. The app runs one uvicorn worker, so one registry sees every request.
    """

    def __init__(
        self,
        *,
        store: Any,
        model_factory: Callable[[str], Any],
        web: WebSearch,
        checker: LinkChecker | None = None,
        max_shoppers: int = 500,
    ) -> None:
        self._store = store
        self._model_factory = model_factory
        self._web = web
        self._checker = checker
        self._max = max_shoppers
        self._shoppers: OrderedDict[tuple[str, str], Shopper] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, user_id: str, recipient: Recipient) -> Shopper:
        key = (user_id, recipient.id)
        with self._lock:
            shopper = self._shoppers.get(key)
            if shopper is not None:
                self._shoppers.move_to_end(key)
                shopper.update_profile(recipient)
                return shopper
        memory = self._store.load_shopper(user_id, recipient.id)
        shopper = Shopper(
            user_id=user_id,
            recipient=recipient,
            memory=memory,
            model=self._model_factory("chat"),
            web=self._web,
            checker=self._checker,
            save=lambda m: self._store.save_shopper(user_id, m),
        )
        with self._lock:
            existing = self._shoppers.get(key)
            if existing is not None:  # another request built it first
                return existing
            self._shoppers[key] = shopper
            while len(self._shoppers) > self._max:
                self._shoppers.popitem(last=False)  # memory is saved, so it can be rebuilt
        return shopper

    def peek(self, user_id: str, recipient_id: str) -> Shopper | None:
        with self._lock:
            return self._shoppers.get((user_id, recipient_id))

    def forget(self, user_id: str, recipient_id: str) -> None:
        """A person was removed: drop their agent and its saved memory."""
        with self._lock:
            self._shoppers.pop((user_id, recipient_id), None)
        self._store.delete_shopper(user_id, recipient_id)


def shopper_tool(shopper: Shopper, integrations: list[Integration], log: RunLog) -> Any:
    """Expose a long-lived shopper to the orchestrator as a tool.

    Strands' Agent.as_tool() would also work, but its lock belongs to each wrapper. A shopper is
    shared by the chat and the gift-search button, so this tool takes the shopper's own lock and
    merges the products it found into the orchestrator's run log.
    """
    recipient = shopper.recipient
    description = (
        f"Ask {recipient.name}'s long-lived shopping agent for gift ideas. It remembers earlier "
        "requests about them. Pass any new context from the user."
    )

    @tool(name=recipient_tool_name(recipient.id), description=description)
    async def ask_specialist(request: str) -> str:
        """Ask this person's shopping agent for gift ideas, passing any new context from the user.

        Args:
            request: What the user wants, including new details such as a budget or dislikes.
        """
        text, run_log = await shopper.ask(request, integrations)
        for hit in run_log.products:
            log.add_products(hit.recipient_id, hit.retailer,
                             [SearchResult(hit.title, hit.url, hit.snippet)])
        for name in run_log.tool_names:
            log.add_tool(name)
        log.integrations_added.extend(i for i in run_log.integrations_added if i not in log.integrations_added)
        return text or "No recommendations this time."

    return ask_specialist


def build_orchestrator(
    *,
    state: KnowledgeState,
    user_id: str,
    registry: ShopperRegistry,
    model_factory: Callable[[str], Any],
    log: RunLog,
    messages: list[dict[str, Any]] | None = None,
) -> Agent:
    """The chat agent. Built per chat turn; the shoppers it calls are long-lived."""
    roster: list[str] = []
    tools: list[Any] = []
    for recipient in state.recipients:
        roster.append(f"- {recipient.name}: {recipient_tool_name(recipient.id)}")
        tools.append(shopper_tool(registry.get(user_id, recipient), state.integrations, log))
    if not roster:
        roster.append("- No people yet. Ask the user to add people in the setup form first.")
    tools.extend(make_registry_tools(RunContext(integrations=state.integrations, log=log)))
    return Agent(
        model=model_factory("chat"),
        name="holiday-helper-orchestrator",
        system_prompt=ORCHESTRATOR_PROMPT.format(roster="\n".join(roster)),
        tools=tools,
        messages=messages or [],
        callback_handler=None,
    )


def gift_request(recipient: Recipient, context: str = "") -> str:
    task = (
        f"Find up to four gifts for {recipient.name}. Use search_retailer, then list each product, "
        "its real link and a reason of 15 words or fewer."
    )
    if context.strip():
        task += f"\n\nNew context from the user: {context.strip()[:1000]}"
    return task


def fifteen_words(text: str) -> str:
    words = " ".join(text.split()).split(" ")
    return " ".join(words[:15])


def fallback_ideas(recipient: Recipient, hits: list[ProductHit], created_at: str) -> list[GiftIdea]:
    """If structured extraction fails, still show only products the tool actually found."""
    ideas: list[GiftIdea] = []
    for hit in hits[:4]:
        description = fifteen_words(hit.snippet or hit.title)
        if not description:
            continue
        ideas.append(GiftIdea(
            id=f"g-{hashlib.sha256(f'{recipient.id}|{hit.url}'.encode()).hexdigest()[:12]}",
            recipient_id=recipient.id,
            title=hit.title[:160],
            description=description,
            url=hit.url,
            retailer=hit.retailer,
            source_title=hit.title,
            created_at=created_at,
        ))
    return ideas


async def extract_gift_ideas(
    *,
    extraction_model: Any,
    recipient: Recipient,
    agent_text: str,
    hits: list[ProductHit],
) -> list[GiftIdea]:
    """Turn the specialist's recommendations into cards using only observed product links."""
    if not hits:
        return []
    created_at = now_iso()
    by_index = {hit.source_index: hit for hit in hits}
    listing = "\n".join(
        f"[{hit.source_index}] {hit.retailer} | {hit.title} | {hit.url} | {hit.snippet[:240]}"
        for hit in hits
    )
    prompt = (
        f"RECIPIENT: {recipient.name}\n"
        f"LIKES: {', '.join(recipient.likes)}\n"
        f"BRANDS: {', '.join(recipient.brands)}\n"
        f"HINTS: {recipient.hints}\n\n"
        f"SPECIALIST ANSWER:\n{agent_text[:3000]}\n\n"
        f"OBSERVED PRODUCT LINKS:\n{listing}\n\n"
        "Choose up to four distinct products from OBSERVED PRODUCT LINKS. Return each source_index, "
        "a short product title, and a gift-fit description of 15 words or fewer. Never use a URL "
        "that is not in the list."
    )
    output: GiftExtraction | None = None
    try:
        async for event in extraction_model.structured_output(
            GiftExtraction,
            [{"role": "user", "content": [{"text": prompt}]}],
            system_prompt=(
                "You turn gift recommendations into structured cards. Select only supplied source "
                "indexes. Descriptions must be 15 words or fewer and explain why the gift fits."
            ),
        ):
            if "output" in event:
                output = event["output"]
    except Exception:  # noqa: BLE001 - the fallback below still produces source-backed cards
        output = None

    ideas: list[GiftIdea] = []
    seen: set[str] = set()
    if output is not None:
        for suggestion in output.ideas:
            hit = by_index.get(suggestion.source_index)
            if hit is None or hit.url in seen:
                continue
            description = fifteen_words(suggestion.description)
            if not description:
                continue
            seen.add(hit.url)
            ideas.append(GiftIdea(
                id=f"g-{uuid.uuid4().hex[:12]}",
                recipient_id=recipient.id,
                title=(suggestion.title.strip() or hit.title)[:160],
                description=description,
                url=hit.url,
                retailer=hit.retailer,
                source_title=hit.title,
                created_at=created_at,
            ))
    return ideas or fallback_ideas(recipient, hits, created_at)