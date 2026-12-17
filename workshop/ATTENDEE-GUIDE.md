# AWS Holiday Helper: two-hour attendee guide

You deploy a gift-shopping agent into your own AWS account, add up to five real people, and use an
orchestrator to find gifts for them. Everything runs in your browser except the initial repository
clone and a short code tour.

Terms used in the lab:

- **Model**: Amazon Ergo 1.0 on Amazon Bedrock. It writes text and chooses tools.
- **Agent**: a model, a system prompt, and tools in a loop.
- **Strands**: the open-source toolkit that runs the agent loop.
- **Orchestrator**: the landing-page agent you chat with.
- **Specialist**: an agent created for one person on your gift list.
- **CloudFormation stack**: the AWS resources created and deleted together.

## 0-10 min: clone and start the stack

### 1. Clone the workshop repository

```bash
git clone https://github.com/lswans/strands-holiday-helper.git
cd strands-holiday-helper
```

### 2. Sign in with the AWS CLI

Need to install the AWS CLI first? Use [DEPLOY.md](DEPLOY.md), which also has these commands as
single lines for Windows.

From the cloned repository, sign in using your normal AWS CLI method. New accounts can use
`aws login`. Confirm the account number before deploying:

```bash
aws login
aws sts get-caller-identity
```

You need administrator access because the stack creates IAM, network, compute, database, sign-in,
and CloudFront resources.

### 3. Deploy the CloudFormation template

Use your account's home Region: the one shown in the console's top-right corner. Replace
`us-east-1` in every command below with it (`us-east-2` or `us-west-2`). New sign-up accounts deny
other Regions with an `explicit deny in a service control policy` error.

Run one command with your own email address:

```bash
aws cloudformation deploy \
  --stack-name holiday-helper \
  --template-file infra/holiday-helper.yaml \
  --capabilities CAPABILITY_IAM \
  --parameter-overrides SignInEmail=you@example.com \
  --region us-east-1
```

Every other parameter keeps its default. The CLI uses your own credentials and bypasses the
console's Role Manager. No service role or bootstrap stack is needed.

### 4. Get your app link

When the deploy command finishes, run:

```bash
aws cloudformation describe-stacks \
  --stack-name holiday-helper \
  --region us-east-1 \
  --query "Stacks[0].Outputs[?OutputKey=='HelperUrl'].OutputValue" \
  --output text
```

If you prefer the console upload flow, see the README. New accounts need a one-time service role
for that path.

The stack enters `CREATE_IN_PROGRESS`. Keep this tab open. It takes about 20 minutes, mostly
CloudFront. Continue with the first discussion while it builds.

## 10-25 min, STOP 1: models, knowledge bases and this app's store

### What is the model doing?

Ergo is not storing your recipients. It reads the current prompt, decides whether to call a tool,
reads the tool result, and writes a reply. In this app the orchestrator chooses which specialist
to call. A specialist chooses a retailer search and then describes the products the tool found.

The model can still make mistakes. That is why product URLs do not come from model text. They come
from search results that the application checked.

### What is a Bedrock knowledge base?

A Bedrock knowledge base is a managed retrieval layer over your source content. Source documents
can live in S3. During ingestion, Bedrock chunks the text, calls an embeddings model, and stores
the vectors in the vector store you chose. **S3 Vectors** is one of those choices. At query time,
the service retrieves relevant chunks and gives them to a model or an agent.

The knowledge base lives in the regional Amazon Bedrock service. Its source bucket and vector
store are separate resources in your account.

If you later need a KB, the console path is **Amazon Bedrock > Knowledge bases > Create >
Knowledge base with vector store**. You choose an S3 data source, an embeddings model and a vector
store, then sync the data source. **Do not create one for this lab.** It adds resources without
improving this app's five small recipient profiles.

### What does this app use instead?

The app has a small exact knowledge store:

- recipient facts, so Maya's agent does not read Alex's facts;
- saved gift cards;
- declarative retailer adapters.

On a laptop it is a JSON file. In the hosted stack it is one DynamoDB table. There are at most five
recipient records, so vector search would add cost and latency without adding useful retrieval.

Retailer adapters are data, not generated code. An agent can register a new public store domain,
but it cannot write Python or make an arbitrary HTTP request. It can only run a site-restricted
public product search through the app's safe adapter.

## 25-40 min: sign in and add your people

### 5. Open the app

When the stack shows `CREATE_COMPLETE`, open **Outputs > HelperUrl**. Check the email for the
temporary password. Sign in and choose a new password.

### 6. Add one to five people

Choose **Add your first person**. For each real person, enter:

- their name;
- what they like, separated by commas;
- brands they like;
- stores they like;
- hints, such as a new home, sizes, a hobby they want to try, or something they already own.

Add another person if you like, then choose **Save and find gifts**. The app saves the list and
runs one specialist agent for each person.

For a fast start, `sample-data/people.json` in your clone has three fictional people you can copy
into the form.

You should see one card per person. Each product has a real retailer link and a description of 15
words or fewer. If a card says no verified products were found, add a more specific interest or
store and retry from that person's card.

## 40-55 min: inspect the gift cards and the agent boundaries

Open `backend/coach/agents.py` in your clone and find `recipient_prompt()`.

Notice that each specialist prompt contains only one person's facts. Then find
`build_orchestrator()`. It creates a specialist for each recipient and passes them to the
orchestrator with `as_tool()`.

Find `product_url_allowed()` and `extract_gift_ideas()`. The model cannot put an arbitrary URL on a
card. The code only uses links it saw in search results, and only after checking HTTPS, retailer
domain and product path.

## 55-75 min, STOP 2: subagents and the orchestrator

### What are subagents?

A subagent is an agent used by another agent. It has its own prompt, model context and tools. It is
not a separate deployment in this app. These specialists are ordinary Python objects created when
a request starts.

### How do Strands agents interact?

Strands turns a specialist into a callable tool with `Agent.as_tool()`. The orchestrator's model
sees a tool name such as `shop_for_r_maya`, chooses it, and passes a task. The specialist runs its
own agent loop, calls its retailer tools, and returns its answer to the orchestrator. The
orchestrator then writes the user-facing reply.

### How does that work here?

Ask the landing chat: **"Find a gift for Maya"**. The orchestrator calls Maya's specialist. Then ask
about everyone. It calls each relevant specialist and combines the answers. The chips below the
reply show which specialist ran.

Each specialist's search results go into a shared run log. That log becomes the source list and
the only allowed source for gift cards. The agents share product observations, not private
recipient profiles.

## 75-95 min: make the orchestrator do more

Try these prompts:

1. `Find something for Maya under $50 that fits her new apartment.`
2. `Compare a practical gift for Alex with something handmade for Maya.`
3. `I want to shop at a store that is not on your list. Can you add it?`

For the third prompt, give the orchestrator a real public store name and domain. It can register a
safe search adapter. It cannot add arbitrary code. This is the extension point for a new retailer
integration.

If keyless search is rate-limited, ask the presenter for a Tavily key. The stack can be updated with
the key, or you can retry later.

## 95-110 min: optional code challenges

Choose one:

1. Change `recipient_prompt()` so recommendations include a price range from the hints.
2. Add a declarative retailer entry to `DEFAULT_INTEGRATIONS` and test its product path rule.
3. Add a unit test proving that a specialist prompt contains only its own recipient's facts.

Run the backend tests in `backend`:

```bash
uv sync
uv run pytest
```

Run the frontend tests in `frontend`:

```bash
npm install
npm test
npm run typecheck
```

### Advanced challenge: restock notifications

Restock notifications are deliberately not in the app. Build them as an extension.

A complete design needs:

- a scheduled worker that checks approved retailer APIs or feeds;
- per-user subscriptions with explicit opt-in;
- idempotent stock-change events;
- backoff and rate-limit handling;
- browser notifications through a service worker, or email through a verified sender;
- tests using a fake stock feed, with no real retailer calls.

Do not put retailer credentials in the browser and do not scrape sites that prohibit it.

## 110-120 min: clean up

Delete the stack before you leave. It removes the server, NAT gateway, CloudFront link, Cognito
user pool and DynamoDB table with your recipient data. CloudFront takes the longest.

In CloudFormation, select `holiday-helper`, choose **Delete**, and confirm. Wait for the stack to
disappear.

Or use the repository teardown script from the cloned repository:

```bash
bash infra/teardown.sh --stack holiday-helper --region us-east-1
```

## Troubleshooting

| Symptom | What to do |
|---|---|
| Stack says "Deploy in US East..." | Use `us-east-1`, `us-east-2` or `us-west-2` in the command. |
| `explicit deny in a service control policy` | Use your account's home Region in every command. |
| `Your session has expired` | Run `aws login` again, with the same `--profile` if you used one. |
| Server signal timed out | Check **Image URI**. The presenter must publish the image before the stack can start. |
| No password email | Check spam, then verify the email parameter. |
| Model access error | Revisit the prework. The app shows the specific Bedrock fix. |
| No gift cards | Try more specific interests, check search status, or retry. Keyless search can be rate-limited. |
| API offline | Wait a minute for the service to restart, then refresh. |
| Daily limit reached | The hosted stack caps gift searches and chat messages per user per day. |

## What you built

You deployed an orchestrator and up to five recipient specialists. Exact recipient and adapter
knowledge lives in DynamoDB. Product links come from checked public search results. No Bedrock
knowledge base, vector store, Aurora cluster or AgentCore Memory is needed for this design.