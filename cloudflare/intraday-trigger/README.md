# A-share intraday snapshot trigger

This Cloudflare Worker invokes the existing `Update Intraday Market Snapshot`
workflow in `xwan008/a-market-data` at 09:37, 10:37, 13:17, and 14:27
Asia/Shanghai, Monday to Friday. The Cron expression is in UTC. It only has a
scheduled handler and does not publish a public HTTP endpoint.

## Deploy in the browser (no local Git or CLI)

1. In Cloudflare, go to **Workers & Pages > Create application > Import a
   repository**. Connect GitHub and select `xwan008/a-market-data`.
2. Name the Worker `a-market-intraday-trigger`, set the production branch to
   `main` and the root directory to `cloudflare/intraday-trigger`, then select
   **Save and Deploy**. This directory contains the Wrangler configuration and
   source code. The first deployment can succeed without a token, but the
   scheduled handler will fail until the secret is added.
3. Create a fine-grained GitHub personal access token limited to
   `xwan008/a-market-data` with **Actions: Read and write**. Keep it private.
   In the Cloudflare Worker, select **Settings > Variables and Secrets > Add**,
   choose **Secret**, name it `GITHUB_TOKEN`, paste the token and **Deploy**.
4. Confirm the Worker has UTC Cron triggers `37 1,2 * * MON-FRI`,
   `17 5 * * MON-FRI`, and `27 6 * * MON-FRI`. Trigger
   propagation can take up to 15 minutes. Restrict Workers Builds watch paths
   to `cloudflare/intraday-trigger/**` so market-data commits do not redeploy
   the Worker.
5. At the next trading-day slot, verify the Worker invocation succeeded, the
   GitHub run has event `workflow_dispatch` and conclusion `success`, and
   `research/intraday_focus_snapshot.json` has the corresponding current slot,
   run ID, formal research envelope (schema 3, FORMAL, research_only=true), and per-stock quality gates. ChatGPT reads at
   09:39, 10:39, 13:19 and 14:29 Beijing time; follow
   `skill/INTRADAY_FOCUS_UPGRADE_DRAFT.md` for the current contract.

The Worker skips invocations delivered 150 seconds or more after their planned
time, consistent with the producer's slot guard; the consumer also verifies
its own quote freshness and publication time. GitHub API
errors fail the invocation and appear in Cloudflare logs. The Worker never
writes the repository's file trigger or its market data directly.
