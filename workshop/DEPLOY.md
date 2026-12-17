# Deploy AWS Holiday Helper with the AWS CLI

Each command is one line, so it pastes into macOS Terminal, Linux, Windows PowerShell or Command
Prompt without changes. Run them in order.

## 1. Install Git and the AWS CLI

You need AWS CLI version 2.32.0 or later for `aws login`.

**macOS**

```bash
curl "https://awscli.amazonaws.com/AWSCLIV2.pkg" -o "AWSCLIV2.pkg" && sudo installer -pkg AWSCLIV2.pkg -target /
```

Git: run `git --version`. If macOS offers to install the developer tools, accept.

**Windows** (PowerShell)

```powershell
msiexec.exe /i https://awscli.amazonaws.com/AWSCLIV2.msi
```

Git: install from [git-scm.com/download/win](https://git-scm.com/download/win). Close and reopen
PowerShell after both installers finish.

**Linux** (x86_64)

```bash
curl "https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip" -o "awscliv2.zip" && unzip -q awscliv2.zip && sudo ./aws/install --update
```

Git: `sudo apt install git` or `sudo dnf install git`.

Check both tools:

```bash
aws --version
git --version
```

`aws --version` must show `aws-cli/2.32.0` or higher. Other systems: see the
[AWS CLI install guide](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html).

## 2. Get the code

```bash
git clone https://github.com/lswans/strands-holiday-helper.git
cd strands-holiday-helper
```

## 3. Pick your Region and sign in to AWS

The commands below use `us-east-1`. Open the AWS console and look at the Region in the top-right
corner. If it shows **US East (Ohio)** use `us-east-2`; if **US West (Oregon)** use `us-west-2`.
Replace `us-east-1` in every command with that Region. Accounts created with AWS's new sign-up
experience may only allow their home Region; any other Region fails with an `explicit deny in a
service control policy` error.

```bash
aws login --region us-east-1
```

A browser opens. Sign in to your AWS account the same way you sign in to the console, then return
to the terminal. Confirm the account number:

```bash
aws sts get-caller-identity --region us-east-1
```

## 4. Deploy

Replace `you@example.com` with your own email address. AWS sends your temporary password there.

```bash
aws cloudformation deploy --stack-name holiday-helper --template-file infra/holiday-helper.yaml --capabilities CAPABILITY_IAM --parameter-overrides SignInEmail=you@example.com --region us-east-1 --no-fail-on-empty-changeset
```

The command waits until the stack is ready, about 20 minutes. It ends with
`Successfully created/updated stack - holiday-helper`. Running it again is safe: it updates the
same stack or reports no changes.

## 5. Open the app

```bash
aws cloudformation describe-stacks --stack-name holiday-helper --region us-east-1 --query "Stacks[0].Outputs[?OutputKey=='HelperUrl'].OutputValue" --output text
```

Open the link it prints. Sign in with your email and the temporary password from AWS, then choose
a new password.

## 6. Delete everything when done

The server and network bill by the hour until you delete the stack.

```bash
aws cloudformation delete-stack --stack-name holiday-helper --region us-east-1
aws cloudformation wait stack-delete-complete --stack-name holiday-helper --region us-east-1
```

This deletes your gift lists too. It cannot be undone.

## Optional: get an email if spending passes $10

**You can skip this. It is not needed for the workshop.** The workshop costs about $1 to $3, and
a new account's free credits usually cover it. Add an alert only if you want a warning before your
bill grows, for example if you forget to delete the stack.

Replace `you@example.com` with your email and `us-east-1` with your Region from step 3:

```bash
aws budgets create-budget --region us-east-1 --account-id "$(aws sts get-caller-identity --query Account --output text)" --budget '{"BudgetName":"holiday-helper-10-usd","BudgetLimit":{"Amount":"10","Unit":"USD"},"TimeUnit":"MONTHLY","BudgetType":"COST"}' --notifications-with-subscribers '[{"Notification":{"NotificationType":"ACTUAL","ComparisonOperator":"GREATER_THAN","Threshold":80,"ThresholdType":"PERCENTAGE"},"Subscribers":[{"SubscriptionType":"EMAIL","Address":"you@example.com"}]}]'
```

AWS emails you when this month's actual spend passes $8, which is 80% of $10. The alert only
warns you. It does not stop or delete anything. The budget itself is free.

On Windows PowerShell, or if you prefer the console, use
[Create a budget](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-create.html)
and pick the **Monthly cost budget** template.

To remove the alert later:

```bash
aws budgets delete-budget --region us-east-1 --account-id "$(aws sts get-caller-identity --query Account --output text)" --budget-name holiday-helper-10-usd
```

## If something fails

| Message | Fix |
|---|---|
| `aws: command not found` | Reopen the terminal after installing |
| `Invalid choice: 'login'` | Update the AWS CLI to 2.32.0 or later |
| `Unable to locate credentials` | Run step 3 again |
| `explicit deny in a service control policy` | Use your account's home Region from step 3 |
| `Profile default is already configured` | Answer `n`, then sign in with `aws login --profile workshop` and add `--profile workshop` to every command |
| `Your session has expired` | Run `aws login` again; if you used `--profile`, add it to every command too |
| `Failed to create/update the stack` | Open CloudFormation > `holiday-helper` > **Events** and read the first `CREATE_FAILED` row |
| App says model is throttled | Request more Bedrock quota for Amazon Ergo 1.0 in **Service Quotas** |