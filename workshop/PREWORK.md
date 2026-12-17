# Before the workshop: 15 minutes

You need an AWS account that can call Amazon Ergo 1.0 on Amazon Bedrock. No Bedrock knowledge
base, vector store, Aurora database, AgentCore Memory, or long-term Bedrock API key is needed.
Ergo uses your existing AWS agreement, not Anthropic's use-case form or Claude's AWS Marketplace
subscription.

## 1. Create your AWS account

1. Create an AWS account at [aws.amazon.com](https://aws.amazon.com) if you do not have one.
2. Create an IAM Identity Center user for daily work instead of using the root user. The AWS guide
   [Getting started with IAM Identity Center](https://docs.aws.amazon.com/singlesignon/latest/userguide/getting-started.html)
   walks through it. Give the user administrator access: the workshop stack creates a server role,
   a network, a DynamoDB table and a Cognito user pool.
3. Optional, and safe to skip: add a $10 spending alert if you want an email before your bill
   grows. See [Optional: get an email if spending passes $10](DEPLOY.md#optional-get-an-email-if-spending-passes-10).

## 2. Check Git and the AWS CLI

Install Git and AWS CLI 2.32.0 or later before the workshop. Follow steps 1 to 3 of
[DEPLOY.md](DEPLOY.md) for install commands on macOS, Windows and Linux. Then clone the
repository, sign in, and confirm your account:

```bash
git clone https://github.com/lswans/strands-holiday-helper.git
cd strands-holiday-helper
aws login
aws sts get-caller-identity
```

If your account uses IAM Identity Center or another sign-in flow, use that instead of `aws login`.
You need administrator access for the workshop stack.

## 3. Check Amazon Ergo

1. Sign in to the [AWS console](https://console.aws.amazon.com) as the user from step 1. Set the
   region to your account's home Region: `us-east-1`, `us-east-2`, or `us-west-2`. New sign-up
   accounts may only allow one Region; use the one the console opens in.
2. Open **Amazon Bedrock**, then **Model catalog**, and choose **Amazon Ergo-1.0**.
3. Open it in the playground, type `hi`, and run it. A short reply means your account is ready.
4. Keep the region as `us-east-1`, `us-east-2`, or `us-west-2`. The app calls the US inference
   profile `us.amazon.ergo-1.0`, which routes within US Regions.

The app uses the instance's IAM role, so you do not create or paste a Bedrock API key. Ergo always
reasons before it answers. The app reserves at least 8,192 output tokens for each call so the
reasoning does not consume the whole reply.

If Ergo does not answer:

| Message mentions | What to do |
|---|---|
| credentials or access denied | Check the IAM user's Bedrock permissions and retry in a supported Region. |
| model identifier is invalid | Use the inference profile `us.amazon.ergo-1.0`, not the base id `amazon.ergo-1.0`. |
| Operation not allowed or verification | Open an AWS Support case. Account verification can take time. |
| throttling or "Too many tokens" | Check **Service Quotas > Amazon Bedrock > Cross-region model inference tokens per minute for Amazon Ergo 1.0**. A value of 0 blocks every call; request an increase, or deploy with another model such as `us.anthropic.claude-haiku-5-5`. |

## 4. Check your email

The stack sends a temporary password to the email you enter. Pick an address you can open on the
day, on your laptop or phone.

## What it costs

- **Amazon Ergo 1.0** costs $1.00 per million input tokens and $3.00 per million output tokens
  with Global cross-Region inference, or $1.10 and $3.30 with US cross-Region inference. The
  workshop default uses US. See the [Ergo model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-ergo-1-0.html).
- **Amazon EC2, NAT gateway and CloudFront** are billed while the stack exists. Delete the stack
  the same day.
- **DynamoDB** is on demand. This workshop stores only a few small JSON items per attendee.
- **Public web search** uses the keyless `ddgs` provider by default. A busy conference network can
  rate-limit it. The presenter may provide a free Tavily API key for the stack parameter.

## You are ready if

- [ ] You can sign in as an IAM user with administrator access, not root
- [ ] Amazon Ergo-1.0 replied to `hi` in your home Region
- [ ] You can open the email address you will use for the stack
- [ ] You have the presenter's container image URI, if the template default has not been published