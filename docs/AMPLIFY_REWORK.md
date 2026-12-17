# Amplify rework: options and plan

Status: proposal only. Nothing here is built. The workshop keeps the current CloudFormation stack
(`infra/holiday-helper.yaml`): EC2 in a private subnet, CloudFront with a VPC origin, Cognito and
DynamoDB.

## The rule every option must keep

An attendee deploys with one command and their email, from their own account, with no other setup:

```bash
aws cloudformation deploy --stack-name holiday-helper --template-file infra/holiday-helper.yaml --capabilities CAPABILITY_IAM --parameter-overrides SignInEmail=you@example.com --region us-east-1 --no-fail-on-empty-changeset
```

No fork, no GitHub App install, no `aws amplifygen3` commands, no Node.js on the attendee's laptop.

## What the new Amplify offers

From the Amplify user guide (December 2026):

- Hosting for static sites (Vite `dist`) and server-rendered apps (Next.js, Nuxt, Astro, SvelteKit).
  Server code runs as Node.js compute functions.
- An optional backend: managed Postgres, a Data API, and user sign-in.
- Integrations: Amazon Bedrock (pinned to one model or inference profile), Amazon S3, Aurora DSQL,
  and private resources in a VPC.
- Preview and production environments for each app.

Limits that matter here ([quotas](https://docs.aws.amazon.com/amplify/latest/userguide/quotas-chapter.html)):

| Limit | Value |
|---|---|
| Compute function timeout | 60 s |
| Compute function memory | 2,048 MB |
| Middleware timeout | 10 s |
| Concurrent deployments, free Basic plan | 1 |
| Backends per account, free Basic plan | 2 |
| Regions with backends | us-east-1, us-east-2, us-west-2, ap-south-1, ap-southeast-2, ap-northeast-1, eu-west-1, eu-west-2, eu-north-1 |

There is no Python runtime. The agents would have to run in Node.js to move into Amplify.

## CloudFormation support

CloudFormation has these resource types
([reference](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/AWS_AmplifyGen3.html)):

- `AWS::AmplifyGen3::App` (with production and preview environments)
- `AWS::AmplifyGen3::Environment`
- `AWS::AmplifyGen3::IntegrationConfiguration`
- `AWS::AmplifyGen3::IntegrationConnection`
- `AWS::AmplifyGen3::NetworkConnector`
- `AWS::AmplifyGen3::DomainAssociation`

**None of them uploads code.** An app gets code from a Git source (`SourceConfig.GitHubSource`) or
from an upload. A Git source needs the Amplify GitHub App installed for the repository, which
breaks the rule above for attendees.

The upload path exists in the API (checked in botocore 1.45.3, service `amplifygen3`):

1. `CreateSourceUpload` with the zip's digest. It returns a `SourceUploadId` and a presigned `UploadUrl`.
2. PUT the zip to `UploadUrl`.
3. `CreateDeployment` for `AppName` and `EnvironmentName` with
   `SourceConfig.ManualUploadSource = { SourceUploadId, SourceType: PREBUILT_ARTIFACT }`.
4. Poll `GetDeployment` until `Status` is `SUCCEEDED` or `FAILED`.

Something inside the stack has to make these calls. Both options below use that.

## Option A: website on Amplify, agents stay on EC2

### Shape

```
Browser -> Amplify (website)
        -> CloudFront -> VPC origin -> EC2 container (FastAPI + Strands agents)
                                          |-> Bedrock, DynamoDB
```

### Changes

| Part | Change |
|---|---|
| Template | Add `AWS::AmplifyGen3::App` (no Git source) and its environment role. Add `amplifygen3:CreateSourceUpload`, `CreateDeployment`, `GetDeployment` to `HelperRole`, scoped to this app. New output: `HelperUrl` points at the Amplify URL. |
| Boot script | After the health check passes, zip `/app/frontend/dist` from the running image, add `config.json` (API URL, Cognito pool and client IDs), and run the upload steps above. Skip the upload when the image digest has not changed. |
| Container image | Needs boto3 1.45 or later for the `amplifygen3` client. The image already holds the built site. |
| Frontend | Read `config.json` at start-up instead of assuming the API lives on the same address. Today it calls `/api/health` on its own origin to learn the Cognito settings. |
| Backend | Allow the Amplify origin in CORS, for `/api/*` only. Keep the Cognito token check. |
| CloudFront | Stays, for the API. The website routes can go. |

### Trade-offs

| Item | Today | Option A |
|---|---|---|
| Attendee command | One `cloudformation deploy` | Same |
| EC2, NAT gateway, CloudFront | Yes | Still yes |
| Hourly cost | ~$0.07/hour | Same, plus Amplify usage |
| URLs | 1 | 2 |
| Moving parts | Template + image | Template + image + Amplify app + upload step |
| Code changes | None | Boot script, frontend config, CORS, IAM |

Option A shows Amplify in the workshop but does not save money or steps.

## Option B: full port to Amplify, deployed by CloudFormation

### Shape

```
Browser -> Amplify (Next.js pages + server routes running the agents)
              |-> Bedrock integration (us.amazon.ergo-1.0)
              |-> Amplify Postgres (people, ideas, shopper memory)
              '-> Amplify sign-in
```

### Changes

| Part | Today | Option B |
|---|---|---|
| Agents | Python Strands in FastAPI | Strands TypeScript SDK in Next.js route handlers |
| Model | `BedrockModel` with the instance role | Bedrock integration; `BEDROCK_REGION` and `BEDROCK_MODEL_ID` env vars |
| Storage | DynamoDB items | Postgres tables: `people`, `gift_ideas`, `retailers`, `shopper_memory` |
| Sign-in | Cognito user pool | Amplify sign-in |
| Long-lived shoppers | Kept in server memory by `ShopperRegistry` | Rebuilt from `shopper_memory` on every request |
| One request per person | `asyncio.Lock` in `Shopper` | A row lock or an advisory lock in Postgres |
| Streaming | Server-sent events from FastAPI | Response streaming from route handlers (supported) |
| Infra | VPC, NAT, EC2, CloudFront, Cognito, DynamoDB | One Amplify app, a Bedrock integration, and the upload step |
| Upload step | Not needed | A Lambda custom resource that downloads the release zip and runs the upload steps |
| Release artifact | Container image on ECR Public | A prebuilt `.amplify` zip attached to each GitHub release (or a public S3 object) |

### Risks to check first

1. **Strands TypeScript SDK coverage.** We use `Agent`, `@tool`, `SlidingWindowConversationManager`,
   `stream_async`, changing `system_prompt` between calls, and loading `messages`. Confirm each exists.
2. **The 60 s limit.** "Find gifts" for 5 people runs 5 shoppers, each with up to 4 searches and
   link checks. Measure p95 today. If it is near 60 s, run one person per request from the browser.
3. **The custom resource's boto3.** The Lambda Python runtime may ship an older boto3 without
   `amplifygen3`. Bundle boto3 in a layer, or sign the three API calls directly.
4. **Free plan accounts.** Confirm the Amplify app, backend and Bedrock integration work there, and
   that cross-Region inference (`us.` profile) is allowed.
5. **Region list.** Backends exist in 9 Regions. A home Region outside that list cannot run it.
6. **Sign-in email quota.** The shared sender allows 100 auth emails per account per day. That is
   fine per attendee, since each has their own account.
7. **Teardown.** Deleting the stack must delete the app, its backend and its data.
   Check `DeletionPolicy` behaviour on `AWS::AmplifyGen3::App`.

### Trade-offs

| Item | Today | Option B |
|---|---|---|
| Attendee command | One `cloudformation deploy` | Same |
| Hourly cost | ~$0.07/hour | None; usage only |
| Deploy time | ~20 min | Expected to be a few minutes (not measured) |
| Release | Build and push a container image | Build and attach a zip |
| Code changes | None | Every backend file and its tests; frontend sign-in |

## Suggested order, if we pick this up

1. Spike: one Strands TypeScript agent with a tool, streamed from a Next.js route on Amplify, calling
   `us.amazon.ergo-1.0`. Deploy it by hand with `aws amplifygen3 deploy`.
2. Spike: a CloudFormation stack with `AWS::AmplifyGen3::App` plus a custom resource that uploads a
   prebuilt zip. Test it in a Free plan account in us-east-2.
3. Measure the 60 s risk with today's app: time "Find gifts" for 5 people.
4. Decide between A and B from the spike results.
5. Port behind the existing tests: keep `backend/tests` as the behaviour spec and rewrite them in
   TypeScript alongside the code.
6. Update `workshop/DEPLOY.md`, `docs/DESIGN.md`, the slides, and the teardown skill.

## Sources

- [Amplify: Tutorial: Deploy a website](https://docs.aws.amazon.com/amplify/latest/userguide/getting-started.html)
- [Amplify: Configuration reference](https://docs.aws.amazon.com/amplify/latest/userguide/yml-specification-syntax.html)
- [Amplify: Deploy without Git](https://docs.aws.amazon.com/amplify/latest/userguide/manual-deploys.html)
- [Amplify: SSR supported features](https://docs.aws.amazon.com/amplify/latest/userguide/ssr-supported-features.html)
- [Amplify: Amazon Bedrock integration](https://docs.aws.amazon.com/amplify/latest/userguide/integrations-amazon-bedrock.html)
- [Amplify: Quotas](https://docs.aws.amazon.com/amplify/latest/userguide/quotas-chapter.html)
- [CloudFormation: AWS Amplify Gen 3 resource types](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/AWS_AmplifyGen3.html)
- [CloudFormation: AWS::AmplifyGen3::App](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-amplifygen3-app.html)
