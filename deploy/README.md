# EC2 deployment

The portfolio is a separate Compose project named `cinema-portfolio`, with its own PostgreSQL volume,
Redis, worker, scheduler, and Mailpit. Existing applications and their volumes are not removed. The
proxy uses public HTTPS port 443; the existing application may continue to use port 80. Application
and Mailpit ports bind only to loopback on the server. The deployment does not prune Docker resources.
It requires at least 3 GiB of free disk space and 1 GiB of available memory for the initial
start. Updates to an already running installation require 768 MiB of available memory.

The application uses a **test mailbox**, not real email delivery. The Mailpit interface is served on a
separate HTTPS hostname and requires its own credentials. Anyone with those credentials can read
messages in that test mailbox, so use only demo accounts and share access deliberately.

## Server prerequisites

- A Linux EC2 instance with Docker Compose, Systems Manager Agent, and a working instance profile.
- TCP port 443 reachable from the internet, with no existing process bound to that port.
- Two DNS names pointing to the instance: one for the API and one for the protected mailbox. Caddy
  obtains certificates using the TLS-ALPN challenge on port 443; port 80 is not changed.
- The public repository cloned to `/opt/online-cinema-portfolio`, and a root-owned file
  `/etc/online-cinema-portfolio.env` readable only by root. The file must contain values for
  `POSTGRES_PASSWORD`, `JWT_SECRET` (at least 32 bytes), `PUBLIC_API_URL` (the API HTTPS URL),
  `CINEMA_DOMAIN`, `MAIL_DOMAIN`, `MAIL_AUTH_USER`, and `MAIL_AUTH_HASH` (a bcrypt hash). Generate
  passwords privately; never commit the environment file or plaintext credentials.

On the first deployment, `deploy/apply.sh` generates separate random MinIO credentials on the
server if they are missing and stores them in this root-only environment file. MinIO has no published
host port. Its data stays in the dedicated `cinema-portfolio_avatar_data` Docker volume; keep that
volume when updating the application so avatar files remain available. Back up this volume along
with the database if avatars must survive server loss.

For a Stripe sandbox demo, set `STRIPE_SECRET_KEY` and `STRIPE_WEBHOOK_SECRET` in the same
server environment file. In Stripe, set the HTTPS webhook URL to `/api/v1/payments/webhook`
on the API domain and subscribe to `checkout.session.completed` and `checkout.session.expired`.
Checkout returns `503` until Stripe is configured. Cart, orders and other API features still work.

For a manual test on the server, run `sudo bash deploy/apply.sh` from the checked-out repository.
The script validates the Compose configuration, builds and starts the isolated stack, and verifies
the local readiness endpoint. Verify both HTTPS hostnames and the previous application separately.

## Automatic deployment

Create the CloudFormation stack from `deploy/aws-bootstrap.json`, supplying the target instance ID
and allowing IAM role creation. It uses the account's existing GitHub OIDC identity provider. The
resulting role accepts only the `main` branch of this repository, can send only the portfolio SSM
document to the selected instance, and can read command results. It does not reuse or change the
previous project's role or SSM document.

Set these repository variables before enabling deployment:

- `AWS_REGION`, `EC2_INSTANCE_ID`, and `EC2_DEPLOY_ROLE_ARN` (the stack output).
- `CINEMA_PUBLIC_URL` and `CINEMA_MAIL_URL`, both starting with `https://`.
- `AWS_DEPLOY_ENABLED=true` only after the server checkout, environment, DNS, security group, and
  CloudFormation stack are ready.

After a push or merge to `main`, the workflow runs style checks, type checks and tests before it
authenticates using OIDC and invokes the scoped Systems Manager document. That document checks the
tested revision against the current tip of `main` before deployment. The workflow then checks the
public readiness endpoint and confirms that both documentation and the mailbox reject anonymous
access. A failed or skipped deploy is not evidence of a successful release.

If GitHub misses a push event, run `gh workflow run tests.yml --ref main`. The manual run
uses the same tests, deployment checks and AWS permissions as a push to `main`.
