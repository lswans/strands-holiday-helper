# AWS Holiday Helper: design

AWS Holiday Helper is a workshop application for finding gifts for up to five real people. It uses
Strands Agents with Amazon Ergo 1.0 on Amazon Bedrock, a React website, and a small shared
knowledge store. The hosted version runs in the attendee's own account.

## Architecture

```text
 Browser (React)                         Private EC2, no public IP
   |  HTTPS + SSE                         FastAPI + built React site
   v                                      |
 CloudFront -- VPC origin, HTTP 8000 --->  +-- knowledge.py
   |                                      |    local JSON | DynamoDB
 Cognito access token                     +-- agents.py
                                          |    orchestrator
                                          |      +-- recipient agent: Maya
                                          |      +-- recipient agent: Alex
                                          |      +-- ... up to five
                                          +-- search.py -> public web search
                                          +-- Bedrock -> Amazon Ergo 1.0
```

CloudFormation creates the table, server, sign-in and HTTPS link. It does not create a Bedrock
knowledge base or an AgentCore Memory. The application creates its logical knowledge store on the
first read or write: a local JSON file on a laptop, or one DynamoDB item per signed-in user in the
hosted stack.

## The model and the knowledge store are different things

The model writes text and decides which tool to call. It is not the system of record.

The knowledge store holds exact JSON:

| Data | Why exact storage fits |
|---|---|
| Recipient profiles | At most five small records, each with strict user isolation |
| Gift ideas | Stable cards with known product URLs and recipient ids |
| Retailer adapters | Structured domains, query prefixes, product path checks and instructions |

A Bedrock knowledge base would turn source documents into chunks and embeddings in a vector
store, then retrieve similar chunks at query time. That is useful for a large document library.
It is unnecessary for five small profiles. It also does not execute tools. For this workshop,
exact reads are cheaper, faster, deterministic and easier to explain.

Add a Bedrock KB later if students add hundreds of pages of unstructured store policies or buying
guides. Keep recipient facts and the tool registry in the exact store.

## Retailer integrations are data, not generated code

An `Integration` contains a public DNS domain, a search query prefix, product path hints and a
short instruction for agents. The app seeds Amazon, Target, Walmart and Etsy adapters. The agent
may register another public retailer with `register_retailer`.

The safety boundary is deliberate:

- there is no `code` field and no dynamic Python execution;
- registration accepts a DNS name, not a URL, IP address, local host or path;
- the only operation is public web search through the configured search provider;
- search results must be HTTPS and match the adapter's domain;
- built-in adapters also require a product-page path such as `/dp/`, `/p/`, `/ip/` or `/listing/`;
- the app never fetches a product page on the server, so a model cannot turn the tool into an
  arbitrary HTTP client.

Students can add a store by changing a declarative manifest rather than writing a new agent.

## One specialist agent per person

Each person gets one long-lived Strands `Agent`, a `Shopper`, held by the app's
`ShopperRegistry`. The first request about a person builds it; every later request, from the
**Find gifts** button or from the chat, reuses the same agent. Each shopper has:

- a system prompt with only that person's likes, brands, stores and hints, plus notes it saved;
- a running conversation, so a later request ("cheaper", "she already has one") builds on the last;
- `search_retailer`, bound to that person, and `update_my_notes`, which rewrites the notes part of
  its own system prompt when the user says something that should apply from now on;
- the safe registry tools;
- no tools that can read another recipient's profile.

After each run the notes and a compact, text-only copy of the conversation are saved beside the
user's knowledge item (`<user>#shopper#<recipient>` in DynamoDB). A restart rebuilds the same
agent from it. Editing a person refreshes the agent's facts and keeps its history. Removing a
person deletes the agent and its saved memory. Requests about one person run one at a time.

The orchestrator is built per chat turn. It gets one `shop_for_<recipient_id>` tool per person,
each calling that person's shopper. (Strands' `Agent.as_tool(preserve_context=True)` keeps history
too, but its lock belongs to each wrapper; the gift button and the chat share one shopper, so the
tool takes the shopper's own lock.) For a question about one person it calls one specialist. For
a request about everyone it calls each relevant specialist and combines the answers.

### The Strands code

These excerpts come from [`backend/coach/agents.py`](../backend/coach/agents.py), trimmed for
reading. `...` marks removed lines.

**1. Build the subagent once.** A `Shopper` wraps one Strands `Agent` for one person. Saved
notes and history are loaded back in, so a restart gives the same agent.

```python
from strands import Agent, tool
from strands.agent.conversation_manager import SlidingWindowConversationManager

class Shopper:
    def __init__(self, *, user_id, recipient, memory, model, web, checker, save):
        self.recipient = recipient
        self.notes = memory.notes if memory else ""
        self.lock = asyncio.Lock()
        ...
        self.agent = Agent(
            model=model,
            name=f"gift-shopper-{recipient.id}",
            system_prompt=recipient_prompt(recipient, self.notes),
            tools=make_recipient_tools(recipient, self.ctx, web, checker, self._set_notes),
            messages=list(memory.messages) if memory else [],
            conversation_manager=SlidingWindowConversationManager(window_size=HISTORY_MESSAGES),
            callback_handler=None,
        )
```

**2. Let the subagent update its own system prompt.** `update_my_notes` is a tool the agent can
call. It rewrites the notes block, and Strands uses the new prompt on the next model call.

```python
@tool
def update_my_notes(notes: str) -> str:
    """Replace your saved notes about this person. They become part of your instructions.
    ...
    """
    ctx.log.add_tool("update_my_notes")
    saved = on_notes(notes)          # Shopper._set_notes
    return json.dumps({"ok": True, "notes": saved})

# In Shopper:
def _set_notes(self, notes: str) -> str:
    self.notes = " ".join(notes.split())[:MAX_NOTES_CHARS]
    self.agent.system_prompt = recipient_prompt(self.recipient, self.notes)
    return self.notes
```

**3. Reuse it on every request.** Each request is one more turn in the same conversation. After
the turn, the notes and a compact history are saved to the store.

```python
async def ask(self, prompt: str, integrations: list[Integration]) -> tuple[str, RunLog]:
    async with self.lock:                      # one request per person at a time
        ...
        async for event in self.agent.stream_async(prompt):
            if "result" in event:
                final = str(event["result"]).strip()
        await asyncio.to_thread(self._save, self.memory())
        return final, log
```

`ShopperRegistry.get()` returns the live `Shopper` if one exists. Otherwise it builds one from
saved memory:

```python
def get(self, user_id: str, recipient: Recipient) -> Shopper:
    key = (user_id, recipient.id)
    with self._lock:
        shopper = self._shoppers.get(key)
        if shopper is not None:
            shopper.update_profile(recipient)  # keep history, refresh the facts
            return shopper
    memory = self._store.load_shopper(user_id, recipient.id)
    shopper = Shopper(user_id=user_id, recipient=recipient, memory=memory,
                      model=self._model_factory("chat"), ...)
    ...
```

**4. Give the orchestrator one tool per subagent.** Each tool forwards the request to that
person's long-lived `Shopper`.

```python
def shopper_tool(shopper: Shopper, integrations, log) -> Any:
    recipient = shopper.recipient

    @tool(name=recipient_tool_name(recipient.id), description=description)
    async def ask_specialist(request: str) -> str:
        text, run_log = await shopper.ask(request, integrations)
        ...
        return text or "No recommendations this time."

    return ask_specialist


def build_orchestrator(*, state, user_id, registry, model_factory, log, messages=None) -> Agent:
    tools = [shopper_tool(registry.get(user_id, r), state.integrations, log)
             for r in state.recipients]
    tools.extend(make_registry_tools(RunContext(integrations=state.integrations, log=log)))
    return Agent(
        model=model_factory("chat"),
        name="holiday-helper-orchestrator",
        system_prompt=ORCHESTRATOR_PROMPT.format(roster=...),
        tools=tools,
        messages=messages or [],
        callback_handler=None,
    )
```

## Dead product links

Search indexes keep pages after a retailer removes the product. Before a result reaches an agent,
`coach/links.py` fetches each candidate once. A 404 or 410, Amazon's "dogs of Amazon" page, or a
redirect to the retailer's home or search page drops the link. Timeouts, bot checks (403, 503) and
off-site redirects keep it, so a blocked check never empties every card. It only fetches URLs that
already passed the HTTPS, domain and product-path checks, refuses hosts that resolve to private
addresses, follows redirects only to product pages on the same retailer, and reads at most 64 KB.
Set `COACH_LINK_CHECK=off` to skip it.

The browser's SSE stream reports the specialist tool calls as chips. Product sources observed by
all specialists are returned as a `sources` event.

## Real product cards

Product cards never use a model-written URL.

```text
specialist calls search_retailer
  -> site-restricted public search
  -> HTTPS + retailer domain + product path checks
  -> RunLog records each observed URL with a source_index
  -> structured extraction selects source indexes and writes <=15 words
  -> code builds the card from the observed URL
```

If extraction fails or selects an invalid index, the fallback uses the observed search results
directly. It still never invents a URL. If search is unavailable or returns no matching product
pages, the card list stays empty and the UI says so.

The 15-word limit is enforced in Python after model output. The model's description is only text;
the URL, retailer and source title come from the search result.

## Setup and chat flows

1. The user adds one to five people in the setup form.
2. `PUT /api/users/{user_id}/recipients` replaces the recipient list with stable ids.
3. `POST /api/users/{user_id}/ideas` runs the selected specialists and streams one `ideas` event
   per person. The UI groups those cards under the matching person.
4. The landing chat sends a message to the orchestrator. It calls recipient agents as tools and
   streams text, tool events and source links.
5. Chat history is session-local and bounded to 20 messages. There is no long-term memory claim.

## Hosted security

- The browser signs in through the stack's Cognito user pool. There is no public sign-up.
- The workshop deploys with `aws cloudformation deploy`, using the attendee's signed-in CLI
  permissions. This avoids the console's account-level Role Manager path.
- Every user route verifies the access token's signature, issuer, expiry, token use and app client.
  The user id comes from the token, never from a request body.
- CloudFront is the only public entry point. The EC2 instance has no public IP.
- The container uses host networking for the instance role's IMDSv2 credentials. The app binds the
  instance's private IP, not `0.0.0.0`; the security group only allows CloudFront's origin-facing
  prefix list on port 8000.
- The instance role can invoke Bedrock and read/write only its own DynamoDB table.
- Recipient data is not sent to the search provider. Only the agent's product query is searched.
- Daily hosted caps limit gift searches and chat messages per user.

## Cost shape

Per use: Bedrock tokens and public web search. The hosted stack also runs a small EC2 instance and
a NAT gateway by the hour, plus CloudFront. DynamoDB is on demand and tiny. Delete the stack after
the workshop. No OpenSearch collection, Aurora cluster, S3 vector bucket or AgentCore Memory is
created.

## Restock notifications: student challenge

Restock notifications are intentionally absent. A student can add a scheduled poller, a product
stock adapter, a per-user subscription table and a browser notification channel. A safe design
uses allowlisted retailer APIs, idempotent events, backoff and explicit user opt-in. Do not scrape
sites that prohibit it, and do not put retailer credentials in the browser.