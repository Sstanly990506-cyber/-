# Environment Variables

Production deployments should configure these values in Vercel Environment Variables.

| Name | Required | Purpose |
| --- | --- | --- |
| `DATABASE_URL` | Yes | Shared PostgreSQL storage for orders, customers, finance data, audits, and settings. |
| `APP_SESSION_SECRET` | Yes | Stable session signing secret. Use a random value with at least 32 bytes. |
| `GOOGLE_MAPS_API_KEY` | Optional | Google Routes API 的伺服器金鑰；設定後才提供道路距離與時間。 |
| `OPENAI_API_KEY` | Optional | Enables AI order recognition. Hide AI tools in settings if this is not configured. |
| `LINE_CHANNEL_SECRET` | Optional | LINE Messaging API channel secret. Required for webhook signature verification. |
| `LINE_CHANNEL_ACCESS_TOKEN` | Optional | LINE Messaging API channel access token. Required for LINE replies and push notifications. |
| `INIT_ADMIN_PASSWORD` | First deploy | Initial admin password bootstrap. Change it after setup. |
| `FINANCE_MODULE_PASSWORD` | Optional | Initial finance module password bootstrap. |

Generate a session secret locally:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Keep secrets out of source control, build logs and browser code. Supply the same
independently generated secret to every instance through the runtime secret manager.
The existing `SESSION_SECRET` alias is supported. `APP_SESSION_SECRET` takes precedence.

### Production startup and rotation

Set `APP_ENV=production` outside Vercel. A value of `production` or `prod` in
`APP_ENV`, `VERCEL_ENV` or `VERCEL_TARGET_ENV` enables startup validation.
`VERCEL=1` also enables it unless `VERCEL_ENV` explicitly identifies development
or preview. Use separate test credentials for previews. Set `APP_ENV=production`
on an isolated staging instance to exercise the same validation.

Before rollout, check the PostgreSQL URL syntax and the independent signing key
(at least 32 bytes) using staging secrets. Startup checks configuration only.
Confirm database connectivity, login, remembered sessions and draft recovery
with synthetic records before promoting. No schema migration is required.

Before changing keys, finish pending saves, resolve unsent drafts and reconcile
pending LINE pushes on every device. Encrypted browser data may be unreadable
after rotation. Switch all workers together, then sign in again and refresh any
open account settings. Old signed sessions and remembered login cookies expire
on key change. For a code rollback, retain the current valid configuration and
revert the release. Restoring an earlier key could revalidate old sessions.
Never reactivate a compromised key.

## LINE Messaging API

Set the LINE Developers webhook URL to:

```text
https://www.sanqingco.com/api/line/webhook
```

After deployment, send `綁定` to the LINE official account. The system stores that
chat as a notification destination. Then the notification center and finance screen
can push reminders to LINE.

Supported LINE reply commands include:

- `綁定`
- `狀態`
- `提醒`
- `工單 115060162`
- `未完成工單`
- `客戶 三青`
- `應收 佳德`
- `應付 油墨`
- `庫存 紙`

LINE replies also include quick-reply buttons for common actions, so users can
tap `未完成工單`, `查工單`, `查客戶`, `查應收`, `查庫存`, `狀態`, `提醒`, or `說明`
without memorizing command words.

In groups or multi-person chats, the bot stays quiet unless it is mentioned.
Any group member can use `@三青 ...`, for example `@三青 未完成工單`,
`@三青 工單 115060162`, or `@三青 客戶 佳德`. Plain chat messages and
plain command text stay quiet.

Customer groups must be bound to one customer by an administrator in the website's
notification center. An unbound group that mentions the bot to ask about an order
is registered for binding and creates a staff task. Customer replies show only the
bound customer's order number, product name and status. The default list is pending
orders; buttons provide completed/sent lists and pagination. No delivery or estimated
completion date is sent, and no automatic order-status push is enabled. Orders with
known creation times appear newest first; legacy orders without one are identified
as having an unknown creation time and appear afterward.

Missing orders create a LINE customer-query task in the notification center.
Repeated questions for the same group and order are counted in one pending task;
repeated deliveries of the same LINE event are not counted twice. Staff with
notification access can mark the task handled and reply to the customer manually.
A later new question reopens it while retaining prior handling history.

## 營運與授權更新

請參閱 [OPERATIONS_FIXES.md](OPERATIONS_FIXES.md)：道路服務、實際成本、完整報表、後端財務解鎖與登入撤銷。
